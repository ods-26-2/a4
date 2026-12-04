"""python test_placar.py -- confere a regra do placar do mock"""
import os
import tempfile

os.environ.setdefault("A4_DADOS_DIR", tempfile.mkdtemp())  # as partidas do teste nao vao para back/dados

from fastapi import HTTPException

from main import Inversao, inverter_lados, nova_partida, placar, preparar_demo, visao


def lance(veredito, lado, anulada=False):
    return {"veredito": veredito, "lado": lado, "anulada": anulada}


def ponto(p, time, n=1):
    """n pontos para o time, cada um com a bola fora na metade em que ele esta agora (os times trocam
    de quadra durante o jogo, entao "fora na metade A" nem sempre e ponto do time A)"""
    for _ in range(n):
        na_a = placar(p)["na_metade_a"]
        p["decisoes"].append(lance("fora", "A" if na_a == time else "B"))


p = nova_partida(pid="teste")
p["decisoes"] = [lance("dentro", "A"), lance("fora", "A"), lance("duvida", "B"),
                 lance("dentro", "B", anulada=True)]
# dentro no lado A e ponto do B; fora no lado A e ponto do A; duvida e anulado nao contam
assert placar(p) == {"sets": {"A": 0, "B": 0}, "pontos": {"A": 1, "B": 1}, "parciais": [], "saque": "A", "vencedor": None,
                     "na_metade_a": "A", "troca": False}, placar(p)

# 25 x 24 nao fecha o set; 26 x 24 fecha
p["decisoes"] = [lance("fora", "A")] * 24 + [lance("fora", "B")] * 24 + [lance("fora", "A")]
assert placar(p)["sets"] == {"A": 0, "B": 0}, placar(p)
p["decisoes"].append(lance("fora", "A"))
assert placar(p)["sets"] == {"A": 1, "B": 0} and placar(p)["pontos"] == {"A": 0, "B": 0}, placar(p)

# 5o set vai a 15
p["decisoes"] = []
for time, n in (("A", 25), ("B", 25), ("A", 25), ("B", 25), ("A", 15)):
    ponto(p, time, n)
assert placar(p) == {"sets": {"A": 3, "B": 2}, "pontos": {"A": 0, "B": 0}, "saque": None, "vencedor": "A",
                     "parciais": [{"A": 25, "B": 0}, {"A": 0, "B": 25}] * 2 + [{"A": 15, "B": 0}],
                     "na_metade_a": placar(p)["na_metade_a"], "troca": placar(p)["troca"]}, placar(p)
# partida decidida: lances depois disso nao contam
p["decisoes"] += [lance("fora", "B")] * 3
assert placar(p)["sets"] == {"A": 3, "B": 2} and placar(p)["pontos"] == {"A": 0, "B": 0}, placar(p)

# saque: comeca com saque_inicial, passa para quem ganhou o ponto
p = nova_partida(pid="saque", saque_inicial="B")
assert placar(p)["saque"] == "B", placar(p)
p["decisoes"] = [lance("fora", "A")]
assert placar(p)["saque"] == "A", placar(p)
p["decisoes"].append(lance("dentro", "A"))                   # dentro no lado A: ponto do B
assert placar(p)["saque"] == "B", placar(p)
# lance anulado nao muda o saque
p["decisoes"].append(lance("fora", "A", anulada=True))
assert placar(p)["saque"] == "B", placar(p)

# o primeiro saque de cada set alterna, nao importa quem fechou o set anterior
p["decisoes"] = []
ponto(p, "B", 25)                                            # B fecha o 1o set
assert placar(p)["sets"] == {"A": 0, "B": 1} and placar(p)["saque"] == "A", placar(p)
ponto(p, "B", 25)                                            # B fecha o 2o set
assert placar(p)["sets"] == {"A": 0, "B": 2} and placar(p)["saque"] == "B", placar(p)
ponto(p, "A", 25)                                            # A fecha o 3o set
assert placar(p)["sets"] == {"A": 1, "B": 2} and placar(p)["saque"] == "A", placar(p)

# areia: melhor de 3, sets a 21, 3o set a 15
p = nova_partida(pid="areia", modalidade="areia")
ponto(p, "A", 20)
ponto(p, "B", 20)
ponto(p, "A")
assert placar(p)["sets"] == {"A": 0, "B": 0}, placar(p)      # 21 x 20 nao fecha
ponto(p, "A")
assert placar(p)["sets"] == {"A": 1, "B": 0} and placar(p)["saque"] == "B", placar(p)
ponto(p, "B", 21)                                            # 1 x 1
ponto(p, "A", 14)
ponto(p, "B", 14)
ponto(p, "A")                                                # 15 x 14 nao fecha o 3o set
assert placar(p)["sets"] == {"A": 1, "B": 1} and placar(p)["pontos"] == {"A": 15, "B": 14}, placar(p)
ponto(p, "A")                                                # 16 x 14 fecha
assert placar(p)["sets"] == {"A": 2, "B": 1} and placar(p)["vencedor"] == "A", placar(p)
assert placar(p)["parciais"] == [{"A": 22, "B": 20}, {"A": 0, "B": 21}, {"A": 16, "B": 14}], placar(p)

# troca de quadra: o lance diz a metade em que a bola quicou (A: antes da rede); o ponto e do time
# que esta nela naquele momento


# areia: troca a cada 7 pontos somados nos sets 1 e 2
p = nova_partida(pid="troca-areia", modalidade="areia")
p["decisoes"] = [lance("fora", "A")] * 6
assert placar(p)["na_metade_a"] == "A" and not placar(p)["troca"], placar(p)
p["decisoes"].append(lance("fora", "A"))                     # 7 x 0: troca
assert placar(p)["pontos"] == {"A": 7, "B": 0} and placar(p)["na_metade_a"] == "B" and placar(p)["troca"], placar(p)
p["decisoes"].append(lance("fora", "B"))                     # o time A agora esta na metade B
assert placar(p)["pontos"] == {"A": 8, "B": 0} and not placar(p)["troca"], placar(p)
p["decisoes"] += [lance("fora", "A")] * 6                    # o time B esta na metade A: 8 x 6
assert placar(p)["pontos"] == {"A": 8, "B": 6} and placar(p)["na_metade_a"] == "A" and placar(p)["troca"], placar(p)

# areia: a virada de set nao troca sozinha (o lado do set e do sorteio); no 3o set, a cada 5
p = nova_partida(pid="troca-3set", modalidade="areia")
ponto(p, "A", 21)
ponto(p, "B", 21)
assert placar(p)["sets"] == {"A": 1, "B": 1} and placar(p)["parciais"] == [{"A": 21, "B": 0}, {"A": 0, "B": 21}]
lado = placar(p)["na_metade_a"]
assert not placar(p)["troca"], placar(p)                     # 21 somados fecham o set, nao trocam
ponto(p, "A", 4)
assert placar(p)["na_metade_a"] == lado, placar(p)
ponto(p, "B")                                                # 4 x 1: 5 somados
assert placar(p)["na_metade_a"] != lado and placar(p)["troca"], placar(p)

# quadra: troca a cada set, menos antes do decisivo (sorteio); no decisivo, quando quem lidera chega a 8
p = nova_partida(pid="troca-quadra")
ponto(p, "A", 24)
assert placar(p)["na_metade_a"] == "A", placar(p)            # nao troca no meio do set
ponto(p, "A")
assert placar(p)["sets"] == {"A": 1, "B": 0} and placar(p)["na_metade_a"] == "B" and placar(p)["troca"], placar(p)
ponto(p, "B", 25)
assert placar(p)["na_metade_a"] == "A", placar(p)
ponto(p, "A", 25)
lado = placar(p)["na_metade_a"]
assert lado == "B", placar(p)
ponto(p, "B", 25)                                            # 2 x 2: o 5o set e o decisivo
assert placar(p)["sets"] == {"A": 2, "B": 2} and placar(p)["na_metade_a"] == lado and not placar(p)["troca"], placar(p)
ponto(p, "B", 7)
ponto(p, "A", 7)
ponto(p, "A")                                                # 8 x 7: o time A lidera e chega a 8
assert placar(p)["na_metade_a"] != lado and placar(p)["troca"], placar(p)
ponto(p, "B")                                                # 8 x 8: nao troca de novo
assert placar(p)["na_metade_a"] != lado and not placar(p)["troca"], placar(p)
assert placar(p)["pontos"] == {"A": 8, "B": 8}, placar(p)

# o arbitro inverte os lados (sorteio do set, troca esquecida): vale a partir do lance seguinte
p = nova_partida(pid="inverte", modalidade="areia")
p["decisoes"] = [lance("fora", "A")] * 2
p["inversoes"] = [{"apos": 2, "operador": "arbitro", "instante": "2026-12-03T12:00:00.000Z"}]
assert placar(p)["na_metade_a"] == "B" and placar(p)["pontos"] == {"A": 2, "B": 0}, placar(p)
p["decisoes"].append(lance("fora", "A"))                     # o time B esta na metade A
assert placar(p)["pontos"] == {"A": 2, "B": 1}, placar(p)

# corrigir lance antigo recalcula as trocas: sem o 1o ponto, 6 x 0 nao troca
p = nova_partida(pid="recalcula", modalidade="areia")
p["decisoes"] = [lance("fora", "A") for _ in range(7)] + [lance("fora", "B")]
assert placar(p)["pontos"] == {"A": 8, "B": 0}, placar(p)
assert [d["time_na_metade"] for d in visao(p)["decisoes"]] == ["A"] * 7 + ["A"], visao(p)["decisoes"]
p["decisoes"][0]["anulada"] = True
assert placar(p)["pontos"] == {"A": 6, "B": 1}, placar(p)
assert visao(p)["decisoes"][-1]["time_na_metade"] == "B", visao(p)["decisoes"][-1]

# rota do arbitro: grava quem inverteu e quando; partida encerrada recusa
p = nova_partida(pid="rota-inverte", modalidade="areia")
p["decisoes"] = [lance("fora", "A")]
v = inverter_lados("rota-inverte", Inversao(operador=" arbitro "))
assert v["placar"]["na_metade_a"] == "B" and p["inversoes"][0]["apos"] == 1, p
assert p["inversoes"][0]["operador"] == "arbitro" and p["inversoes"][0]["instante"], p
p["encerrada"] = True
try:
    inverter_lados("rota-inverte", Inversao(operador="arbitro"))
    raise AssertionError("partida encerrada nao inverte")
except HTTPException as exc:
    assert exc.status_code == 409, exc

# demo configuravel: mesma configuracao mantem os lances, outra recria vazia
d = preparar_demo("quadra", "A")
d["decisoes"] = [lance("fora", "A")]
assert preparar_demo("quadra", "A") is d and len(d["decisoes"]) == 1
d = preparar_demo("areia", "B")
assert d["modalidade"] == "areia" and d["decisoes"] == [] and placar(d)["saque"] == "B", d
for ruim in (("praia", "A"), ("areia", "C")):
    try:
        preparar_demo(*ruim)
        raise AssertionError(f"{ruim} deveria falhar")
    except ValueError:
        pass

print("placar ok")

# ponto marcado pelo arbitro (rally sem queda vista): vale para o time escolhido, sem metade nem veredito de linha;
# fica gravado com quem marcou; desfazer tira; partida encerrada recusa
from main import PontoManual, marcar_ponto  # noqa: E402

p = nova_partida(pid="ponto-manual", modalidade="areia")
v = marcar_ponto("ponto-manual", PontoManual(time="B", operador=" arbitro "))
assert v["placar"]["pontos"] == {"A": 0, "B": 1}, v["placar"]
d = p["decisoes"][-1]
assert d["veredito"] == "ponto" and d["ponto_para"] == "B" and d["origem"] == "manual" and d["operador"] == "arbitro", d
assert visao(p)["decisoes"][-1]["time_na_metade"] is None, visao(p)["decisoes"][-1]
ponto(p, "A", 3)                                   # o resto do jogo segue normal
assert placar(p)["pontos"] == {"A": 3, "B": 1}, placar(p)
d["anulada"] = True                                # o que a rota de desfazer faz (os lances de teste daqui nao
assert placar(p)["pontos"] == {"A": 3, "B": 0}, placar(p)   # tem decisao_id para ela achar)
p["encerrada"] = True
try:
    marcar_ponto("ponto-manual", PontoManual(time="A", operador="arbitro"))
    raise AssertionError("partida encerrada nao recebe ponto")
except HTTPException as exc:
    assert exc.status_code == 409, exc
print("ponto marcado pelo arbitro ok")
