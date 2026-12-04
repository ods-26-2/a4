"""API do A4: Score Manager, correção manual, anulação e integração opcional com P7/Kafka.

Desenvolvimento local (sem Kafka):
    pip install -r requirements.txt
    uvicorn main:app --reload --port 8000

Integração real: configure A4_KAFKA_ENABLED=true e A4_KAFKA_BOOTSTRAP_SERVERS.
O frontend conversa somente com esta API; nunca acessa Kafka diretamente.
Com A4_TOKEN definido, as rotas que alteram o jogo exigem `Authorization: Bearer <token>`.
"""
import asyncio
import bisect
import collections
import functools
import json
import logging
import os
import random
import secrets
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

import campeonato as camp
import numpy as np

from arbitragem import QUADRAS, Detector, calibracao, medida_oficial, para_metros
from jogadores import Jogadores
from praia import Areia
from kafka_bridge import KafkaBridge
from zonas import TOLERANCIA_CM, Registro, ZonaInvalida, erro_quadra_cm, pontos_para_metros, validar_quadra

logging.basicConfig(level=os.getenv("A4_LOG_LEVEL", "INFO"))
log = logging.getLogger("a4")

INTERVALO_S = float(os.getenv("A4_INTERVALO_S", "6"))
MODO_DEMO = os.getenv("A4_MODO_DEMO", "true").lower() in {"1", "true", "yes", "sim"}
# partida demo: modalidade (quadra | areia) e quem saca primeiro (A | B)
DEMO_MODALIDADE = os.getenv("A4_DEMO_MODALIDADE", "quadra").strip().lower()
DEMO_SAQUE = os.getenv("A4_DEMO_SAQUE", "A").strip().upper()
KAFKA_HABILITADO = os.getenv("A4_KAFKA_ENABLED", "false").lower() in {"1", "true", "yes", "sim"}
VEREDITOS = ("dentro", "fora", "duvida")
# CALIBRATION fixada na build (6c, secao 3): carregada do registro na partida; as versoes novas
# chegam depois em ods.i3.calibration. lista separada por virgula, uma por camera
CALIBRACOES = [v.strip() for v in os.getenv("A4_CALIBRACOES", "").split(",") if v.strip()]
# fonte de vídeo do player (decisão do A4): a gravação que a câmera do jogo toca, servida aqui.
# na 6c o vídeo fica fora do barramento; o player toca qualquer URL, então outra fonte é outra URL
P6_VIDEO = Path(os.getenv("A4_P6_VIDEO") or Path(__file__).parent.parent / "old" / "yolo" / "clipe.mp4")
# ponytail: desvio temporario da 6c. o I1 da Jetson le o mp4 sem ritmo e carimba captured_at com a
# hora da leitura (~15 quadros/s num video de 29,97), e a gravidade do arco nao fecha. para as
# cameras daqui ("INV1:29.97,..."), o tempo e frame_index/fps desde o primeiro quadro da sessao.
# sai quando o I1 publicar captured_at = inicio + frame_index/fps
RELOGIO_QUADRO = {cam.strip(): float(fps) for cam, fps in
                  (item.split(":") for item in os.getenv("A4_RELOGIO_QUADRO", "").split(",") if item.strip())}

partidas: dict[str, dict[str, Any]] = {}
campeonatos: dict[str, dict[str, Any]] = {}
equipes: dict[str, dict[str, Any]] = {}             # id -> {id, nome, jogadores: [2 nomes], criada_em}
kafka: KafkaBridge | None = None
registro = Registro()
calibracoes: dict[str, Any] = {}                     # source_id -> Calibracao mais recente
detectores: dict[str, tuple[str, Detector]] = {}     # source_id -> (session_id, Detector)
origem_relogio: dict[str, tuple[str, float]] = {}    # source_id -> (session_id, t do quadro 0), RELOGIO_QUADRO
# último ods.session.started: started_at amarra o captured_at dos lances à posição no vídeo
sessao_p6: dict[str, Any] | None = None
clipes_pedidos: dict[str, str] = {}                  # message_id do ods.s4.capture.command -> decisao_id
# ods.i2.tracks dos ultimos quadros por (camera, sessao): frame_index -> track_id -> predicted, bbox e
# confidence, para completar o ods.s1.position do mesmo quadro (desvio temporario, ver kafka_bridge)
rastros_i2: dict[tuple[str, str], dict[int, dict[str, dict[str, Any]]]] = {}
RASTROS_QUADROS = 60                                 # ~2 s: o S1 publica o mesmo quadro logo depois
# bolas que o S1 mandou na sessao em curso, no tempo do video, para o player desenhar (6c: a
# sobreposicao na tela sai de S1): [(video_s, [[u, v, em_jogo], ...], jogadores, bola_m)], em ordem de tempo;
# bola_m e o ponto do voo 3D em curso (x, y, z) e jogadores os da quadra (jogadores.py)
deteccoes_p6: list[tuple[float, list, list, list | None]] = []
jogadores_cam: dict[str, tuple[str, Jogadores]] = {}  # source_id -> (sessao, jogadores numerados)
areias: dict[str, tuple[str, Areia]] = {}            # source_id -> (sessao, bola 3D e rally da areia)
MAX_DETECCOES = 20000                                # ~11 min de jogo a 30 quadros/s
# os toques da areia no tempo do video da sessao (o player rotula "ATK P3" na hora): video_s -> toque
toques_p6: dict[float, dict] = {}
# endereco da API HTTP do S4 (ex. http://jetson:18084): o player toca o clipe em
# <base>/api/v1/clips/<clip_id>/media, a rota do S4 que serve o arquivo (o media_uri e so o nome)
S4_MIDIA_URL = os.getenv("A4_S4_MEDIA_URL", "").rstrip("/")
REPLAY_ANTES_S, REPLAY_DEPOIS_S = 3.0, 2.0
# 6c (Arquitetura, seção 5): o backend valida, persiste e traduz o que o usuário informa. As
# partidas vão para um arquivo a cada mudança, e o back que reinicia continua o jogo
ARQUIVO_PARTIDAS = Path(os.getenv("A4_DADOS_DIR") or Path(__file__).parent / "dados") / "partidas.json"
# campeonatos: times, tabela de jogos e o resultado de cada jogo; o ranking sai deste arquivo
ARQUIVO_CAMPEONATOS = ARQUIVO_PARTIDAS.with_name("campeonatos.json")
ARQUIVO_EQUIPES = ARQUIVO_PARTIDAS.with_name("equipes.json")
# token do árbitro: sem ele definido, a API fica aberta (desenvolvimento local)
TOKEN = os.getenv("A4_TOKEN") or None
I1_HEARTBEAT_S = 20.0                                # o I1 solta a vez em 60 s sem HEARTBEAT
# a thread do Kafka e as rotas mexem nas mesmas partidas, calibrações e detecções
trava = threading.RLock()


def agora(t: float | None = None):
    """ISO 8601 UTC em milissegundos de t (segundos epoch), ou de agora"""
    return datetime.fromtimestamp(time.time() if t is None else t, timezone.utc).isoformat(
        timespec="milliseconds").replace("+00:00", "Z")


def gravar_json(arquivo, dados):
    """em arquivo temporário trocado no lugar: um back que cai no meio da gravação deixa o
    arquivo anterior inteiro"""
    with trava:
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        temporario = arquivo.with_suffix(".tmp")
        temporario.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temporario, arquivo)


def salvar_campeonatos():
    gravar_json(ARQUIVO_CAMPEONATOS, list(campeonatos.values()))


def carregar_campeonatos():
    """campeonatos salvos; arquivo ilegível é guardado à parte, como o de partidas"""
    if not ARQUIVO_CAMPEONATOS.is_file():
        return
    try:
        salvos = json.loads(ARQUIVO_CAMPEONATOS.read_text(encoding="utf-8"))
        with trava:
            campeonatos.update({c["id"]: c for c in salvos})
        log.info("%d campeonatos carregados de %s", len(salvos), ARQUIVO_CAMPEONATOS)
    except (OSError, ValueError, KeyError, TypeError):
        guardado = ARQUIVO_CAMPEONATOS.with_name(f"campeonatos-ilegivel-{int(time.time())}.json")
        ARQUIVO_CAMPEONATOS.rename(guardado)
        log.exception("Arquivo de campeonatos ilegível; guardado em %s", guardado)


def salvar_equipes():
    gravar_json(ARQUIVO_EQUIPES, list(equipes.values()))


def carregar_equipes():
    """equipes salvas; arquivo ilegível é guardado à parte, como o de partidas"""
    if not ARQUIVO_EQUIPES.is_file():
        return
    try:
        salvas = json.loads(ARQUIVO_EQUIPES.read_text(encoding="utf-8"))
        with trava:
            equipes.update({e["id"]: e for e in salvas})
        log.info("%d equipes carregadas de %s", len(salvas), ARQUIVO_EQUIPES)
    except (OSError, ValueError, KeyError, TypeError):
        guardado = ARQUIVO_EQUIPES.with_name(f"equipes-ilegivel-{int(time.time())}.json")
        ARQUIVO_EQUIPES.rename(guardado)
        log.exception("Arquivo de equipes ilegível; guardado em %s", guardado)


def jogadores_de(nome_time):
    """os jogadores da equipe cadastrada com esse nome (a partida guarda o nome do time), ou []"""
    chave = nome_time.strip().casefold()
    return next((list(e["jogadores"]) for e in equipes.values() if e["nome"].casefold() == chave), [])


def salvar_partidas():
    """grava todas as partidas de uma vez, em arquivo temporário trocado no lugar: um back que
    cai no meio da gravação deixa o arquivo anterior inteiro"""
    with trava:
        ARQUIVO_PARTIDAS.parent.mkdir(parents=True, exist_ok=True)
        temporario = ARQUIVO_PARTIDAS.with_suffix(".tmp")
        temporario.write_text(json.dumps(list(partidas.values()), ensure_ascii=False), encoding="utf-8")
        os.replace(temporario, ARQUIVO_PARTIDAS)


def carregar_partidas():
    """partidas salvas pelo back anterior; arquivo ilegível é guardado à parte e o back sobe vazio"""
    if not ARQUIVO_PARTIDAS.is_file():
        return
    try:
        salvas = json.loads(ARQUIVO_PARTIDAS.read_text(encoding="utf-8"))
        with trava:
            partidas.update({p["id"]: p for p in salvas})
        log.info("%d partidas carregadas de %s", len(salvas), ARQUIVO_PARTIDAS)
    except (OSError, ValueError, KeyError, TypeError):
        guardado = ARQUIVO_PARTIDAS.with_name(f"partidas-ilegivel-{int(time.time())}.json")
        ARQUIVO_PARTIDAS.rename(guardado)
        log.exception("Arquivo de partidas ilegível; guardado em %s e o back começa sem partidas", guardado)


def exige_token(authorization: str | None = Header(default=None)):
    """rotas que alteram o jogo ou movem a câmera: só com o token do árbitro, quando há token"""
    if TOKEN is None:
        return
    if authorization is None or not secrets.compare_digest(authorization.encode(), f"Bearer {TOKEN}".encode()):
        raise HTTPException(401, "token do árbitro ausente ou errado", headers={"WWW-Authenticate": "Bearer"})


# sets_para_vencer: melhor de 5 vence com 3, melhor de 3 com 2; o set de desempate é o último possível
MODALIDADES = {
    "quadra": {"sets_para_vencer": 3, "pontos_set": 25, "pontos_desempate": 15},
    "areia": {"sets_para_vencer": 2, "pontos_set": 21, "pontos_desempate": 15},
}


def regra(p):
    """partidas salvas antes da modalidade existir são de quadra"""
    return MODALIDADES[p.get("modalidade", "quadra")]


def nova_partida(time_a="Time A", time_b="Time B", source_id="cam0", pid=None,
                 modalidade="quadra", saque_inicial="A"):
    p = {"id": pid or str(uuid.uuid4()), "time_a": time_a, "time_b": time_b,
         "source_id": source_id, "modalidade": modalidade, "saque_inicial": saque_inicial,
         "encerrada": False, "decisoes": [], "versao": 0, "criada_em": agora()}
    with trava:
        partidas[p["id"]] = p
        salvar_partidas()
    return p


def preparar_demo(modalidade=None, saque=None):
    """partida `demo` com a configuração pedida. A demo salva com outra configuração é recriada
    vazia: lances de uma modalidade não fazem sentido na outra"""
    modalidade = modalidade or DEMO_MODALIDADE
    saque = saque or DEMO_SAQUE
    if modalidade not in MODALIDADES:
        raise ValueError(f"A4_DEMO_MODALIDADE={modalidade!r}; use {' ou '.join(MODALIDADES)}")
    if saque not in ("A", "B"):
        raise ValueError(f"A4_DEMO_SAQUE={saque!r}; use A ou B")
    demo = partidas.get("demo")
    if demo and (demo.get("modalidade", "quadra"), demo.get("saque_inicial", "A")) == (modalidade, saque):
        return demo
    if demo:
        log.info("Partida demo recriada: %s com saque do %s", modalidade, saque)
    return nova_partida(pid="demo", modalidade=modalidade, saque_inicial=saque)


def outro_lado(x):
    return "B" if x == "A" else "A"


def ganhador(d, na_a="A"):
    """d["lado"] é a metade da quadra onde a bola quicou (A: antes da rede); na_a, o time que estava na
    metade A naquele lance. Dentro dá ponto ao time da outra metade. Fora: perde quem tocou por último
    (d["ultimo_toque"], areia); sem toque visto, ganha o time da metade onde quicou (supõe que o outro bateu)."""
    if d["anulada"]:
        return None
    if d.get("ponto_para"):
        return d["ponto_para"]                       # ponto marcado pelo arbitro: o time escolhido
    if d["veredito"] == "duvida":
        return None
    time = na_a if d["lado"] == "A" else outro_lado(na_a)
    if d["veredito"] == "dentro":
        return outro_lado(time)
    ultimo = d.get("ultimo_toque")
    if ultimo and ultimo.get("metade") in ("A", "B"):
        tocou = na_a if ultimo["metade"] == "A" else outro_lado(na_a)
        return outro_lado(tocou)
    return time


def placar(p, metades=None):
    """Calcula o placar do zero a partir das decisões válidas, inclusive após correções.

    Quadra: melhor de 5, sets a 25 com dois de vantagem, 5º set a 15.
    Areia: melhor de 3, sets a 21 com dois de vantagem, 3º set a 15.
    Saque: quem ganha o ponto saca o próximo; o primeiro saque do set alterna entre os
    times a partir de `saque_inicial`. O estado é derivado, nunca incrementado por efeitos
    colaterais, então corrigir/anular lance antigo recalcula corretamente o placar inteiro.
    Com a partida decidida, lances seguintes não contam e não há saque.
    Troca de quadra (FIVB): na areia, a cada 7 pontos somados nos sets 1 e 2 e a cada 5 no 3º; na
    quadra, a cada set (menos antes do decisivo) e no decisivo quando quem lidera chega a 8. O lado no
    começo do set que vai a sorteio é escolha: o árbitro inverte à mão (p["inversoes"]), e a inversão
    vale do lance seguinte em diante, como a troca esquecida (regra 18.2.3). metades, se dada, recebe o
    time da metade A em cada lance.
    """
    r = regra(p)
    areia = p.get("modalidade", "quadra") == "areia"
    inicial = p.get("saque_inicial", "A")
    inversoes = collections.Counter(i["apos"] for i in p.get("inversoes", []))
    sets, pts = {"A": 0, "B": 0}, {"A": 0, "B": 0}
    parciais = []                                        # placar de cada set fechado
    saque, vencedor = inicial, None
    na_a, troca = "A", False                             # o time na metade A; o último ponto trocou de quadra?
    for i, d in enumerate(p["decisoes"]):
        if inversoes[i] % 2:
            na_a = outro_lado(na_a)
        if metades is not None:
            metades.append(na_a)
        g = ganhador(d, na_a)
        if not g or vencedor:
            continue
        troca = False
        pts[g] += 1
        saque = g
        n_sets = sets["A"] + sets["B"]
        desempate = n_sets == 2 * r["sets_para_vencer"] - 2
        alvo = r["pontos_desempate"] if desempate else r["pontos_set"]
        outro = "B" if g == "A" else "A"
        if pts[g] >= alvo and pts[g] - pts[outro] >= 2:
            sets[g] += 1
            parciais.append(pts)
            pts = {"A": 0, "B": 0}
            if sets[g] == r["sets_para_vencer"]:
                vencedor, saque = g, None
            else:
                # sets ímpares (1º, 3º, 5º) começam com quem sacou primeiro
                saque = inicial if (n_sets + 1) % 2 == 0 else ("B" if inicial == "A" else "A")
                if not areia and n_sets + 1 != 2 * r["sets_para_vencer"] - 2:
                    na_a, troca = outro_lado(na_a), True
        elif areia and (pts["A"] + pts["B"]) % (5 if desempate else 7) == 0:
            na_a, troca = outro_lado(na_a), True
        elif not areia and desempate and pts[g] == 8 and pts[outro] < 8:
            na_a, troca = outro_lado(na_a), True
    if inversoes[len(p["decisoes"])] % 2:
        na_a = outro_lado(na_a)
    return {"sets": sets, "pontos": pts, "parciais": parciais, "saque": saque, "vencedor": vencedor,
            "na_metade_a": na_a, "troca": troca}


def visao(p):
    """a partida para a tela: cada lance diz o time que estava na metade onde a bola quicou"""
    metades = []
    pl = placar(p, metades)
    decisoes = [d | {"time_na_metade": (na_a if d["lado"] == "A" else outro_lado(na_a)) if d.get("lado") else None}
                for d, na_a in zip(p["decisoes"], metades)]
    return ({"modalidade": "quadra", "saque_inicial": "A"}
            | {k: v for k, v in p.items() if k != "versao"}
            | {"decisoes": decisoes, "placar": pl, "regra": regra(p),
               "jogadores_times": {"A": jogadores_de(p["time_a"]), "B": jogadores_de(p["time_b"])}})


def resumo(p):
    """a partida na lista da pagina inicial: sem os lances, so o que a lista mostra"""
    pl = placar(p)
    # partidas salvas antes da modalidade existir sao de quadra (como em regra e visao)
    return {k: p.get(k) for k in ("id", "time_a", "time_b", "source_id", "encerrada", "criada_em", "campeonato")} | {
        "modalidade": p.get("modalidade", "quadra"),
        "lances": len(p["decisoes"]), "placar": {k: pl[k] for k in ("sets", "pontos", "vencedor")}}


def buscar(pid):
    if pid not in partidas:
        raise HTTPException(404, f"partida {pid} nao existe")
    return partidas[pid]


def buscar_decisao(did):
    for p in partidas.values():
        for d in p["decisoes"]:
            if d["decisao_id"] == did:
                return p, d
    raise HTTPException(404, f"decisao {did} nao existe")


def mudou(p):
    with trava:
        p["versao"] += 1
        salvar_partidas()
        atualizar_jogo(p)
        return visao(p)


def atualizar_jogo(p):
    """partida de campeonato: o resultado do jogo acompanha o placar, inclusive correções"""
    ligacao = p.get("campeonato")
    c = ligacao and campeonatos.get(ligacao["id"])
    if not c:
        return
    jogo = next((j for j in c["jogos"] if j["id"] == ligacao["jogo"]), None)
    if jogo is None or jogo.get("partida_id") != p["id"]:
        return
    novo = camp.resultado(placar(p))
    if jogo.get("resultado") != novo:
        jogo["resultado"] = novo
        salvar_campeonatos()


def situacao_jogo(j):
    """a_jogar, ao_vivo, concluido ou interrompido (partida encerrada antes de ter vencedor)"""
    if j.get("resultado"):
        return "concluido"
    p = partidas.get(j.get("partida_id") or "")
    if p is None:
        return "a_jogar"
    return "interrompido" if p["encerrada"] else "ao_vivo"


def visao_campeonato(c):
    jogos = [j | {"situacao": situacao_jogo(j)} for j in c["jogos"]]
    return c | {"jogos": jogos, "regra": MODALIDADES[c["modalidade"]], "ranking": camp.ranking(c)}


def buscar_campeonato(cid):
    if cid not in campeonatos:
        raise HTTPException(404, f"campeonato {cid} nao existe")
    return campeonatos[cid]


def adicionar_decisao(p, decisao):
    """Adiciona uma decisão de forma idempotente por decisao_id."""
    if p["encerrada"]:
        return False
    if any(d["decisao_id"] == decisao["decisao_id"] for d in p["decisoes"]):
        return False
    decisao.setdefault("origem", "automatica")
    decisao.setdefault("operador", None)
    decisao.setdefault("veredito_automatico", None)
    decisao.setdefault("anulada", False)
    decisao.setdefault("instante", agora())
    p["decisoes"].append(decisao)
    mudou(p)
    return True


def sob_trava(funcao):
    """receptores do Kafka: rodam na thread do consumidor, e as rotas leem o mesmo estado"""
    @functools.wraps(funcao)
    def com_trava(*args, **kwargs):
        with trava:
            return funcao(*args, **kwargs)
    return com_trava


def receber_decisao_automatica(decisao: dict[str, Any]):
    """Lance decidido pelo Detector (ods.s1.position): vai para a partida aberta da câmera."""
    source_id = str(decisao.get("source_id", "cam0"))
    # A decisão vai para a partida aberta mais recente associada à câmera de origem.
    candidatas = [p for p in partidas.values() if not p["encerrada"] and p["source_id"] == source_id]
    if not candidatas:
        log.warning("Decisão automática ignorada: nenhuma partida aberta para source_id=%s", source_id)
        return
    p = candidatas[-1]
    # a posicao do lance no video vai junto e fica salva com a partida: a sessao do player so existe na
    # memoria, e o back que reinicia perderia o replay de todos os lances ja decididos
    if sessao_p6 is not None and "instante" in decisao:
        inicio = datetime.fromisoformat(sessao_p6["started_at"].replace("Z", "+00:00")).timestamp()
        decisao["video_s"] = round(datetime.fromisoformat(decisao["instante"].replace("Z", "+00:00")).timestamp() - inicio, 3)
    if adicionar_decisao(p, decisao):
        log.info("Decisão automática %s adicionada à partida %s", decisao.get("decisao_id"), p["id"])


@sob_trava
def receber_calibracao(envelope: dict[str, Any]):
    """Recebe ods.i3.calibration; a mais nova substitui a anterior da mesma câmera."""
    cal = calibracao(envelope)
    calibracoes[cal.source_id] = cal
    log.info("Calibração %s recebida para %s", cal.versao, cal.source_id)


def tempo_do_quadro(envelope: dict[str, Any]) -> float:
    """captured_at em segundos epoch; nas cameras de RELOGIO_QUADRO, frame_index/fps"""
    global sessao_p6
    t_s = datetime.fromisoformat(envelope["captured_at"].replace("Z", "+00:00")).timestamp()
    fps = RELOGIO_QUADRO.get(envelope["source_id"])
    if not fps:
        return t_s
    n = envelope["payload"]["frame_index"]
    sessao, origem = origem_relogio.get(envelope["source_id"], (None, 0.0))
    if sessao != envelope["session_id"]:
        sessao, origem = envelope["session_id"], t_s - n / fps
        origem_relogio[envelope["source_id"]] = (sessao, origem)
    # ponytail: sem P6, ninguem publica ods.session.started desta camera; o relogio faz a sessao do
    # player: o video comeca na origem e a camera esta no quadro n agora (o ao vivo segue o I1).
    # Um ods.session.started de verdade tem preferencia. Sai junto com o RELOGIO_QUADRO
    if sessao_p6 is None or sessao_p6.get("relogio"):
        if sessao_p6 is None or sessao_p6["session_id"] != sessao:
            deteccoes_p6.clear()                      # volta nova do video: o tempo recomeca
            toques_p6.clear()
        sessao_p6 = {"session_id": sessao, "started_at": agora(origem),
                     "publicada_em": agora(time.time() - n / fps), "relogio": True}
    return origem + n / fps


@sob_trava
def receber_rastros(envelope: dict[str, Any]):
    """guarda o ods.i2.tracks da camera de uma partida aberta, para o receber_posicao completar o S1"""
    source_id = envelope["source_id"]
    if not any(not p["encerrada"] and p["source_id"] == source_id for p in partidas.values()):
        return
    chave = (source_id, envelope["session_id"])
    for velha in [k for k in rastros_i2 if k[0] == source_id and k != chave]:
        del rastros_i2[velha]                         # sessao nova da camera: a anterior nao vale
    por_quadro = rastros_i2.setdefault(chave, {})
    por_quadro[envelope["payload"]["frame_index"]] = {
        r["track_id"]: {k: r.get(k) for k in ("predicted", "bbox", "confidence")} for r in envelope["payload"]["tracks"]}
    for n in list(por_quadro)[:-RASTROS_QUADROS]:
        del por_quadro[n]


@sob_trava
def receber_posicao(envelope: dict[str, Any]):
    """Recebe ods.s1.position e passa a bola pela regra, usando a zona salva da câmera."""
    source_id = envelope["source_id"]
    # o barramento é compartilhado: só interessa a câmera de uma partida aberta aqui
    aberta = next((p for p in reversed(partidas.values()) if not p["encerrada"] and p["source_id"] == source_id), None)
    if aberta is None:
        return
    t_s = tempo_do_quadro(envelope)
    # todas as bolas do quadro juntas: a bola em jogo e a que voa, nao um track_id
    # o ods.s1.position nao traz predicted (6c): ponto extrapolado pelo I2 chega como medido. o
    # ajuste do arco descarta o que nao voa, e o I2 so extrapola dentro do horizonte da predicao
    pontos = [(p["track_id"], p["point_px"]) for p in envelope["payload"]["positions"] if p["class"] == "ball"]
    pessoas = [p for p in envelope["payload"]["positions"] if p["class"] == "person"]
    em_jogo, bola_m, jogadores = None, None, []
    cal = calibracoes.get(source_id)
    if cal is not None:
        sessao = envelope["session_id"]
        i2 = rastros_i2.get((source_id, sessao), {}).get(envelope["payload"]["frame_index"], {})
        # sem zona desenhada, a quadra oficial da modalidade da partida (a de praia e menor)
        modalidade = aberta.get("modalidade", "quadra")
        zona = registro.atual(source_id) or medida_oficial(modalidade)
        # jogadores: o pe esta no chao, entao o pixel vai ao chao pela homografia do I3 (6c), sem 3D
        if jogadores_cam.get(source_id, (None,))[0] != sessao:
            jogadores_cam[source_id] = (sessao, Jogadores(*QUADRAS[modalidade]))
        jogadores = jogadores_cam[source_id][1].quadro(
            [(p["track_id"], p["point_px"], para_metros(cal, p["point_px"]), (i2.get(p["track_id"]) or {}).get("bbox"))
             for p in pessoas])
        if modalidade == "areia":
            # areia: a bola 3D em todo quadro e o rally (praia.py) decidem; a bola nao quica, entao o voo de 8
            # pontos e o V da quadra nao valem aqui
            if areias.get(source_id, (None,))[0] != sessao:
                areias[source_id] = (sessao, Areia(cal, zona, source_id))
            jogando = {j["track_id"] for j in jogadores}
            nao_jogam = [(i2.get(p["track_id"]) or {}).get("bbox") for p in pessoas if p["track_id"] not in jogando]
            cands = candidatas_3d(pontos, i2, nao_jogam)
            estado, decisao = areias[source_id][1].quadro(t_s, [c for _, c in cands], [tid for tid, _ in cands],
                                                          jogadores=jogadores)
            for toque in areias[source_id][1].tirar_toques():
                guardar_toque(envelope, toque)
            if estado:
                bola_m = estado["X"]
                em_jogo = cands[estado["usado"]][0] if estado["usado"] is not None else None
        else:
            if detectores.get(source_id, (None,))[0] != sessao:
                detectores[source_id] = (sessao, Detector())  # sessão nova: os track_id antigos não valem
            detector = detectores[source_id][1]
            decisao = detector.quadro(cal, t_s, [(tid, px, i2.get(tid)) for tid, px in pontos], zona)
            if detector.arco is not None and detector.arco.fim == t_s:
                em_jogo = detector.arco.obs[-1][3]           # o ponto que entrou no voo da bola
                bola_m = [round(float(v), 2) for v in detector.arco.em(t_s)]
        if decisao:
            receber_decisao_automatica(decisao)
    guardar_deteccoes(envelope, t_s, pontos, em_jogo, jogadores, bola_m)


def candidatas_3d(pontos, i2, nao_jogam):
    """as bolas do quadro para a bola 3D: (track_id, (u, v, largura)) da caixa que o I2 mediu, a mais confiavel primeiro.
    fica de fora o ponto que o I2 so previu (o filtro preve pela fisica) e a bola dentro da caixa de quem nao
    joga (gandula, arbitro): a bola parada na mao dele nao e a do jogo"""
    saida = []
    for tid, _ in pontos:
        info = i2.get(tid) or {}
        b = info.get("bbox")
        if not b or info.get("predicted"):
            continue
        u, v = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        if any(c and c[0] <= u <= c[2] and c[1] <= v <= c[3] for c in nao_jogam):
            continue
        saida.append((-(info.get("confidence") or 0.0), tid, (u, v, min(b[2] - b[0], b[3] - b[1]))))
    return [(tid, c) for _, tid, c in sorted(saida, key=lambda x: x[0])]


def guardar_toque(envelope, toque):
    """o toque no tempo do video da sessao em curso, para o player rotular na hora (no quadro em que aconteceu)"""
    if sessao_p6 is None or envelope["session_id"] != sessao_p6["session_id"]:
        return
    inicio = datetime.fromisoformat(sessao_p6["started_at"].replace("Z", "+00:00")).timestamp()
    toques_p6[round(toque["t"] - inicio, 3)] = {"numero": toque["numero"], "metade": toque["metade"], "tipo": toque["tipo"],
                                               "px": [round(float(toque["px"][0]), 1), round(float(toque["px"][1]), 1)]}
    while len(toques_p6) > 2000:
        del toques_p6[next(iter(toques_p6))]          # os mais velhos


def guardar_deteccoes(envelope, t_s, pontos, em_jogo, jogadores=(), bola_m=None):
    """bolas e jogadores do quadro no tempo do video da sessao em curso, marcando a bola que o A4 pos no voo"""
    if not (pontos or jogadores) or sessao_p6 is None or envelope["session_id"] != sessao_p6["session_id"]:
        return
    inicio = datetime.fromisoformat(sessao_p6["started_at"].replace("Z", "+00:00")).timestamp()
    deteccoes_p6.append((round(t_s - inicio, 3),
                         [[round(px[0], 1), round(px[1], 1), tid == em_jogo] for tid, px in pontos],
                         list(jogadores), bola_m))
    del deteccoes_p6[:-MAX_DETECCOES]


@sob_trava
def receber_sessao(envelope: dict[str, Any]):
    """ods.session.started (6c, componente com estado): quique em andamento da sessão anterior
    não fecha. A posição também troca o Detector pelo session_id; isto cobre o quique que fica
    parado no meio quando a sessão nova chega antes do primeiro quadro dela."""
    global sessao_p6
    if sessao_p6 is None or sessao_p6["session_id"] != envelope["session_id"]:
        deteccoes_p6.clear()                          # volta nova do replay: o tempo recomeca
        toques_p6.clear()
    # ponytail: uma câmera só no player; por source_id se o A4 mostrar duas
    sessao_p6 = {"session_id": envelope["session_id"], "started_at": envelope["payload"]["started_at"],
                 "publicada_em": envelope["published_at"]}
    for source_id in envelope["payload"].get("sources", []):
        if detectores.get(source_id, (None,))[0] != envelope["session_id"]:
            detectores.pop(source_id, None)


@sob_trava
def receber_clipe(envelope: dict[str, Any]):
    """ods.s4.clip do pedido de replay: o clipe fica no lance e a tela recebe pela partida"""
    did = clipes_pedidos.pop(str(envelope.get("correlation_id")), None)
    if did is None:
        return                                        # clipe de outro pedido ou de outra aplicação
    try:
        p, d = buscar_decisao(did)
    except HTTPException:
        log.warning("Clipe %s chegou para o lance %s, que não existe mais", envelope["payload"].get("clip_id"), did)
        return
    c = envelope["payload"]
    uri = c["media_uri"]
    url = f"{S4_MIDIA_URL}/api/v1/clips/{c['clip_id']}/media" if S4_MIDIA_URL else None
    d["clip"] = {"clip_id": c["clip_id"], "media_uri": uri, "url": url, "start_at": c["start_at"],
                 "end_at": c["end_at"], "expires_at": c["expires_at"]}
    mudou(p)


def comandar_i1(acao):
    """partida ao vivo segura a vez do I1; sem barramento o placar segue e a falha fica no log"""
    if not kafka or not kafka.enabled:
        return
    try:
        kafka.comandar_i1(acao)
    except RuntimeError:
        log.warning("I1 não recebeu %s", acao, exc_info=True)


def ao_vivo():
    """há partida aberta; a "demo" é a partida padrão da tela e não pede o I1"""
    with trava:
        return any(not p["encerrada"] and p["id"] != "demo" for p in partidas.values())


def lance_falso(p):
    """Gera lances fictícios apenas no modo demo local, nunca com Kafka habilitado."""
    v = random.choices(VEREDITOS, weights=(5, 4, 1))[0]
    banda = round(random.uniform(8, 25), 1)
    dist = {"dentro": -random.uniform(banda, 150), "fora": random.uniform(banda, 150),
            "duvida": random.uniform(-banda, banda)}[v]
    adicionar_decisao(p, {
        "decisao_id": str(uuid.uuid4()), "veredito": v, "distancia_cm": round(dist, 1),
        "banda_cm": banda, "lado": random.choice("AB"), "position_m": None,
        "track_id": f"t-{random.randint(1, 999):04d}",
        "source_id": p["source_id"], "artifact_version": f"cal-{p['source_id']}-3", "zones_version": None,
        "origem": "automatica", "operador": None, "veredito_automatico": None,
        "anulada": False, "instante": agora()})


@asynccontextmanager
async def ciclo(_app):
    global kafka
    carregar_partidas()
    carregar_campeonatos()
    carregar_equipes()
    preparar_demo()
    tarefa = None
    registro.carregar()
    if TOKEN is None:
        log.warning("A4_TOKEN não definido: qualquer um que alcance a API altera o jogo e move a câmera.")
    for versao in CALIBRACOES:
        try:
            receber_calibracao(registro.calibracao(versao))
        except (OSError, ValueError, KeyError):
            # o placar e a correcao manual seguem sem a calibracao; o /health mostra o que carregou
            log.exception("Calibração %s fixada na build não carregou do registro %s", versao, registro.raiz)
    if KAFKA_HABILITADO:
        kafka = KafkaBridge(receber_calibracao, receber_posicao, receber_sessao, receber_clipe,
                            ao_receber_rastros=receber_rastros)
        try:
            kafka.start()
        except Exception:
            kafka = None
            log.exception("Não foi possível iniciar a integração Kafka; API seguirá sem barramento")

        async def manter_i1():
            while True:
                await asyncio.sleep(I1_HEARTBEAT_S)
                if ao_vivo():
                    await asyncio.to_thread(comandar_i1, "HEARTBEAT")
        tarefa = asyncio.create_task(manter_i1())
    elif MODO_DEMO:
        async def gerar():
            while True:
                await asyncio.sleep(INTERVALO_S)
                with trava:
                    # toda partida aberta e ainda sem vencedor, inclusive as do campeonato
                    for p in list(partidas.values()):
                        if not p["encerrada"] and not placar(p)["vencedor"]:
                            lance_falso(p)
        tarefa = asyncio.create_task(gerar())
        log.warning("Modo demo ativo: decisões fictícias serão geradas. Defina A4_MODO_DEMO=false para desligar.")
    try:
        yield
    finally:
        if tarefa:
            tarefa.cancel()
            try:
                await tarefa
            except asyncio.CancelledError:
                pass
        if kafka:
            kafka.close()
            kafka = None


app = FastAPI(title="A4 · Score Manager e Camera Framing", lifespan=ciclo)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
# toda rota que altera o jogo ou move a câmera passa por aqui; leitura e /eventos ficam livres
ESCRITA = [Depends(exige_token)]


class NovaPartida(BaseModel):
    time_a: str = Field(default="Time A", min_length=1, max_length=80)
    time_b: str = Field(default="Time B", min_length=1, max_length=80)
    source_id: str = Field(default="cam0", min_length=1, max_length=100)
    modalidade: Literal["quadra", "areia"] = "quadra"
    saque_inicial: Literal["A", "B"] = "A"


class NovaEquipe(BaseModel):
    nome: str = Field(min_length=1, max_length=80)
    jogadores: list[str] = Field(min_length=2, max_length=2)   # dupla de praia

    @field_validator("nome")
    @classmethod
    def _nome(cls, v):
        if not v.strip():
            raise ValueError("o nome da equipe não pode ser vazio")
        return v.strip()

    @field_validator("jogadores")
    @classmethod
    def _jogadores(cls, v):
        v = [j.strip() for j in v]
        if not all(v) or any(len(j) > 60 for j in v):
            raise ValueError("cada jogador precisa de um nome (até 60 letras)")
        return v


class NovoCampeonato(BaseModel):
    nome: str = Field(min_length=1, max_length=120)
    modalidade: Literal["quadra", "areia"] = "quadra"
    times: list[str] = Field(min_length=2, max_length=32)

    @field_validator("times")
    @classmethod
    def times_validos(cls, times):
        times = [t.strip() for t in times if t.strip()]
        if len(times) < 2:
            raise ValueError("o campeonato precisa de pelo menos 2 times")
        if any(len(t) > 80 for t in times):
            raise ValueError("nome de time com mais de 80 caracteres")
        if len({t.casefold() for t in times}) != len(times):
            raise ValueError("há times com o mesmo nome")
        return times


class InicioJogo(BaseModel):
    source_id: str = Field(default="cam0", min_length=1, max_length=100)
    saque_inicial: Literal["A", "B"] = "A"


class PontoManual(BaseModel):
    time: Literal["A", "B"]
    operador: str = Field(min_length=1, max_length=100)


class Inversao(BaseModel):
    operador: str = Field(min_length=1, max_length=100)


class Correcao(BaseModel):
    veredito: str
    operador: str = Field(min_length=1, max_length=100)


class PontoDesenho(BaseModel):
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)


class NovaZona(BaseModel):
    source_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    largura: int = Field(gt=0)                       # tamanho do quadro em que a zona foi desenhada
    altura: int = Field(gt=0)
    pontos: list[PontoDesenho]


@app.get("/health")
def health():
    with trava:
        return {"status": "ok", "kafka_habilitado": bool(kafka and kafka.enabled),
                "modo_demo": MODO_DEMO and not KAFKA_HABILITADO,
                "token": TOKEN is not None,
                "detectores": list(detectores),
                "calibracoes_carregadas": list(calibracoes.keys())}


@app.post("/partidas", dependencies=ESCRITA)
def criar(corpo: NovaPartida):
    with trava:
        p = nova_partida(corpo.time_a.strip(), corpo.time_b.strip(), corpo.source_id.strip(),
                         modalidade=corpo.modalidade, saque_inicial=corpo.saque_inicial)
        resposta = visao(p)
    comandar_i1("START")                             # fora da trava: o envio espera o broker
    return resposta


@app.get("/partidas")
def listar_partidas():
    """a pagina inicial: as em andamento primeiro, depois as encerradas, a mais nova primeiro em cada grupo"""
    with trava:
        todas = list(reversed(partidas.values()))
        return [resumo(p) for p in todas if not p["encerrada"]] + [resumo(p) for p in todas if p["encerrada"]]


@app.get("/equipes")
def listar_equipes():
    with trava:
        return list(reversed(equipes.values()))


@app.post("/equipes", dependencies=ESCRITA)
def criar_equipe(corpo: NovaEquipe):
    with trava:
        # a partida liga a equipe pelo nome do time: nome repetido deixaria a ligacao ambigua
        if any(e["nome"].casefold() == corpo.nome.casefold() for e in equipes.values()):
            raise HTTPException(409, f"já existe uma equipe chamada {corpo.nome}")
        e = {"id": str(uuid.uuid4()), "nome": corpo.nome, "jogadores": corpo.jogadores, "criada_em": agora()}
        equipes[e["id"]] = e
        salvar_equipes()
        return e


@app.post("/equipes/{eid}/remover", dependencies=ESCRITA)
def remover_equipe(eid: str):
    with trava:
        if eid not in equipes:
            raise HTTPException(404, f"equipe {eid} não existe")
        del equipes[eid]
        salvar_equipes()
        return {"removida": eid}


@app.get("/campeonatos")
def listar_campeonatos():
    with trava:
        return [visao_campeonato(c) for c in reversed(campeonatos.values())]


@app.post("/campeonatos", dependencies=ESCRITA)
def criar_campeonato(corpo: NovoCampeonato):
    with trava:
        c = {"id": str(uuid.uuid4()), "nome": corpo.nome.strip(), "modalidade": corpo.modalidade,
             "times": corpo.times, "criado_em": agora(),
             "jogos": [{"id": f"j{i}", "rodada": r, "time_a": a, "time_b": b,
                        "partida_id": None, "resultado": None}
                       for i, (r, a, b) in enumerate(camp.gerar_jogos(corpo.times), 1)]}
        campeonatos[c["id"]] = c
        salvar_campeonatos()
        return visao_campeonato(c)


@app.get("/campeonatos/{cid}")
def ler_campeonato(cid: str):
    with trava:
        return visao_campeonato(buscar_campeonato(cid))


@app.post("/campeonatos/{cid}/jogos/{jid}/iniciar", dependencies=ESCRITA)
def iniciar_jogo(cid: str, jid: str, corpo: InicioJogo):
    """abre a partida do jogo; um jogo interrompido pode ser recomeçado do zero"""
    with trava:
        c = buscar_campeonato(cid)
        jogo = next((j for j in c["jogos"] if j["id"] == jid), None)
        if jogo is None:
            raise HTTPException(404, f"jogo {jid} nao existe no campeonato")
        if situacao_jogo(jogo) in ("ao_vivo", "concluido"):
            raise HTTPException(409, "esse jogo já está em andamento ou concluído")
        p = nova_partida(jogo["time_a"], jogo["time_b"], corpo.source_id.strip(),
                         modalidade=c["modalidade"], saque_inicial=corpo.saque_inicial)
        p["campeonato"] = {"id": c["id"], "nome": c["nome"], "jogo": jid}
        jogo["partida_id"] = p["id"]
        salvar_partidas()
        salvar_campeonatos()
        resposta = visao(p)
    comandar_i1("START")                             # fora da trava: o envio espera o broker
    return resposta


@app.get("/partidas/{pid}")
def ler(pid: str):
    with trava:
        return visao(buscar(pid))


@app.post("/partidas/{pid}/encerrar", dependencies=ESCRITA)
def encerrar(pid: str):
    with trava:
        p = buscar(pid)
        p["encerrada"] = True
        resposta = mudou(p)
    if not ao_vivo():                                # a vez no I1 é da equipe: só solta sem partida aberta
        comandar_i1("STOP")
    return resposta


@app.post("/decisoes/{did}/correcao", dependencies=ESCRITA)
def corrigir(did: str, corpo: Correcao):
    if corpo.veredito not in VEREDITOS:
        raise HTTPException(422, f"veredito deve ser um de {VEREDITOS}")
    with trava:
        p, d = buscar_decisao(did)
        if p["encerrada"]:
            raise HTTPException(409, "partida encerrada; não é possível corrigir decisões")
        if d["anulada"]:
            raise HTTPException(409, "lance anulado; não é possível corrigi-lo")
        if d["origem"] == "automatica" and d["veredito_automatico"] is None:
            d["veredito_automatico"] = d["veredito"]
        d.update(veredito=corpo.veredito, origem="corrigida", operador=corpo.operador.strip())
        mudou(p)
        return dict(d)


@app.post("/partidas/{pid}/ponto", dependencies=ESCRITA)
def marcar_ponto(pid: str, corpo: PontoManual):
    """o arbitro marca o ponto do rally que o sistema nao decidiu (a queda ninguem viu): vale para o time
    escolhido e fica gravado com quem marcou e quando, como lance manual"""
    with trava:
        p = buscar(pid)
        if p["encerrada"]:
            raise HTTPException(409, "partida encerrada; não é possível marcar ponto")
        d = {"decisao_id": str(uuid.uuid4()), "veredito": "ponto", "ponto_para": corpo.time, "lado": None,
             "distancia_cm": 0.0, "banda_cm": 0.0, "position_m": None, "track_id": None, "source_id": p["source_id"],
             "artifact_version": None, "origem": "manual", "operador": corpo.operador.strip(), "instante": agora()}
        p["decisoes"].append(d | {"veredito_automatico": None, "anulada": False})
        areia = areias.get(p["source_id"])
        if areia is not None:
            areia[1].fechar_rally()                  # o rally acabou: a bola morta que cai depois nao vira lance
        return mudou(p)


@app.post("/partidas/{pid}/inverter-lados", dependencies=ESCRITA)
def inverter_lados(pid: str, corpo: Inversao):
    """o árbitro troca os times de metade a partir do próximo lance: o lado do set no sorteio, ou a troca
    de quadra que passou da hora (regra 18.2.3). Fica gravado com quem inverteu e quando"""
    with trava:
        p = buscar(pid)
        if p["encerrada"]:
            raise HTTPException(409, "partida encerrada; não é possível inverter os lados")
        p.setdefault("inversoes", []).append({"apos": len(p["decisoes"]), "operador": corpo.operador.strip(),
                                              "instante": agora()})
        return mudou(p)


@app.post("/pontos/{did}/desfazer", dependencies=ESCRITA)
def desfazer(did: str):
    with trava:
        p, d = buscar_decisao(did)
        if p["encerrada"]:
            raise HTTPException(409, "partida encerrada; não é possível desfazer pontos")
        if d["anulada"]:
            raise HTTPException(409, "este lance já foi desfeito")
        d["anulada"] = True
        return mudou(p)


@app.get("/p6/video")
def video_p6():
    """Pseudo-P6: a gravação para o player do A4. Na 6c o vídeo fica fora do barramento."""
    if not P6_VIDEO.is_file():
        raise HTTPException(404, f"Pseudo-P6 sem vídeo: {P6_VIDEO} não existe. Aponte A4_P6_VIDEO para um .mp4.")
    return FileResponse(P6_VIDEO, media_type="video/mp4")


@app.get("/p6/deteccoes")
def deteccoes_do_p6(de: float, ate: float):
    """bolas e jogadores do S1 entre de e ate (segundos do video), para a sobreposicao do player e o campinho"""
    with trava:
        i = bisect.bisect_left(deteccoes_p6, de, key=lambda d: d[0])
        j = bisect.bisect_right(deteccoes_p6, ate, key=lambda d: d[0])
        return [{"t": t, "bolas": bolas, "jogadores": jog, "bola_m": bola_m, "toque": toques_p6.get(t)}
                for t, bolas, jog, bola_m in deteccoes_p6[i:j]]


@app.get("/p6/malha")
def malha(source_id: str, modalidade: Literal["quadra", "areia"] = "quadra"):
    """a quadra oficial da modalidade e uma grade de 1 m (com 2 m de zona livre) no chao, em pixels da camera,
    pela homografia do I3: mostra onde o sistema acha que o chao esta"""
    cal = calibracoes.get(source_id)
    if cal is None:
        raise HTTPException(404, f"sem calibracao carregada para {source_id}")
    comprimento, largura = QUADRAS[modalidade]
    inversa = np.linalg.inv(cal.H)

    def px(x, y):
        u, v, w = inversa @ np.array([x, y, 1.0])
        return None if w <= 0 else [round(float(u / w), 1), round(float(v / w), 1)]   # atras da camera: fora

    def linha(*pts):
        pts = [px(*p) for p in pts]
        return pts if all(pts) else None

    grade = [linha((x, -2), (x, largura + 2)) for x in range(-2, int(comprimento) + 3)]
    grade += [linha((-2, y), (comprimento + 2, y)) for y in range(-2, int(largura) + 3)]
    return {"largura": cal.largura, "altura": cal.altura, "versao": cal.versao,
            "quadra": linha((0, 0), (comprimento, 0), (comprimento, largura), (0, largura), (0, 0)),
            "rede": linha((comprimento / 2, 0), (comprimento / 2, largura)), "grade": [g for g in grade if g]}


@app.post("/decisoes/{did}/replay", dependencies=ESCRITA)
def replay(did: str):
    """6c (A4): o replay da jogada é um clipe do S4, pedido por ods.s4.capture.command. O clipe
    chega por ods.s4.clip e aparece no lance; até lá, a tela salta na gravação que já toca."""
    with trava:
        _, d = buscar_decisao(did)
        source_id, instante = d["source_id"], d["instante"]
    if not kafka or not kafka.enabled:
        raise HTTPException(503, "Sem barramento: o replay fica na gravação local.")
    t = datetime.fromisoformat(instante.replace("Z", "+00:00"))
    janela = [(t + timedelta(seconds=s)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
              for s in (-REPLAY_ANTES_S, REPLAY_DEPOIS_S)]
    try:
        pedido = kafka.pedir_clipe(source_id, *janela, f"lance {did}")
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc
    with trava:
        clipes_pedidos[pedido] = did
    return {"pedido": pedido, "start_at": janela[0], "end_at": janela[1]}


@app.get("/p6")
def estado_p6():
    """O que o player precisa: qual vídeo (muda o nome, o player recarrega) e a sessão de replay
    em curso, a que alinha o player à câmera e faz o lance cair em instante - started_at."""
    video = f"{P6_VIDEO.name}-{P6_VIDEO.stat().st_size}" if P6_VIDEO.is_file() else None
    with trava:
        return {"video": video, "sessao": sessao_p6}


@app.get("/camera/estado")
def estado_camera():
    if not kafka or not kafka.enabled:
        return {"conectado": False, "disponivel": False, "estado_recebido": False,
                "pan_deg": 0.0, "tilt_deg": 0.0, "atualizado_em": None, "topico": "ods.p7.state",
                "mensagem": "Kafka/P7 não configurado. Ative A4_KAFKA_ENABLED=true no backend."}
    return kafka.estado_camera()


@app.post("/camera/enquadrar", dependencies=ESCRITA)
def enquadrar(pan_deg: float = 0.0, tilt_deg: float = 0.0):
    if not (-90 <= pan_deg <= 90):                    # faixas do ods.p7.move.command (6c)
        raise HTTPException(422, "pan_deg deve estar entre -90 e 90 graus")
    if not (-45 <= tilt_deg <= 45):
        raise HTTPException(422, "tilt_deg deve estar entre -45 e 45 graus")
    if not kafka or not kafka.enabled:
        raise HTTPException(503, "Integração P7 indisponível. Configure A4_KAFKA_ENABLED=true e reinicie o backend.")
    try:
        return kafka.mover_camera(pan_deg, tilt_deg)
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.get("/zonas/{source_id}")
def ler_zona(source_id: str):
    with trava:
        cal = calibracoes.get(source_id)
        return {"calibracao": cal.versao if cal else None, "zona": registro.resumo(source_id),
                "versoes": registro.versoes(source_id)}


@app.post("/zonas", dependencies=ESCRITA)
def salvar_zona(corpo: NovaZona):
    """Converte o desenho para metros e grava a nova versão de ZONES no registro do A4."""
    with trava:
        cal = calibracoes.get(corpo.source_id)
        if cal is None:
            raise HTTPException(409, f"Sem calibração do I3 para {corpo.source_id}; não dá para converter a zona em metros.")
        pontos = [(p.x, p.y) for p in corpo.pontos]
        try:
            poligono = pontos_para_metros(cal, pontos, corpo.largura, corpo.altura)
            validar_quadra(poligono)
        except ZonaInvalida as exc:
            raise HTTPException(422, str(exc)) from exc
        return gravar_zona(cal, poligono)


@app.post("/zonas/{source_id}/{versao}/usar", dependencies=ESCRITA)
def usar_zona(source_id: str, versao: str):
    """Volta uma zona antiga como versão nova: a mais nova continua sendo a que vale para a
    regra, para o S1 e depois de reiniciar o back."""
    with trava:
        cal = calibracoes.get(source_id)
        if cal is None:
            raise HTTPException(409, f"Sem calibração do I3 para {source_id}; não dá para publicar a zona.")
        antiga = next((v for v in registro.versoes(source_id) if v["artifact_version"] == versao), None)
        if antiga is None:
            raise HTTPException(404, f"zona {versao} nao existe para {source_id}")
        return gravar_zona(cal, [tuple(p) for p in antiga["poligono_m"]])


def gravar_zona(cal, poligono):
    """a quadra e configuracao do proprio A4 (regra de dentro e fora): na 6c o A4 nao produz
    ZONES, entao a versao fica no registro local e nao e anunciada no barramento"""
    registro.salvar(cal, poligono)
    avisos = ["Vale para os próximos lances."]
    erro_cm = erro_quadra_cm(poligono)
    if erro_cm > TOLERANCIA_CM:
        avisos.insert(0, f"O desenho foge {erro_cm:.0f} cm de 18 × 9 m: confira os cantos, senão muitos lances viram dúvida.")
    return registro.resumo(cal.source_id) | {"aviso": " ".join(avisos)}


@app.get("/eventos")
async def eventos(partida: str, request: Request):
    """SSE: envia a partida inteira sempre que houver uma mudança."""
    with trava:
        p = buscar(partida)

    async def stream():
        visto = -1
        while not await request.is_disconnected():
            with trava:
                versao = p["versao"]
                dados = json.dumps(visao(p)) if versao != visto else None
            if dados is not None:
                visto = versao
                yield f"event: partida\ndata: {dados}\n\n"
            await asyncio.sleep(0.3)
    return StreamingResponse(stream(), media_type="text/event-stream")
