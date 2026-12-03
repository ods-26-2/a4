"""rule engine do a4 -- card A4.1 do sprint 3

entra a posicao da bola por quadro (point_px de ods.s1.position) e a calibracao de
ods.i3.calibration; sai uma decisao dentro, fora ou duvida no formato da api do a4.
a decisao automatica e so proposta: o arbitro decide.

o quique sai da trajetoria 3D (trajetoria.py): arcos balisticos e a altura de cada contato.
so contato no chao, dentro da incerteza do ajuste, vira lance; toque de jogador fica no ar.
"""
import copy
import math
import uuid
from collections import namedtuple
from datetime import datetime, timezone

import numpy as np

from trajetoria import (GINASIO, VEL_MAX, Arco, Camera, SIGMA_PX, chegada_ao_chao, contato,
                        contato_conjunto, quique_possivel)

QUADRAS = {"quadra": (18.0, 9.0), "areia": (16.0, 8.0)}  # FIVB; a rede fica no meio do lado longo
CANTOS = ((0.0, 0.0), (18.0, 0.0), (18.0, 9.0), (0.0, 9.0))  # medida oficial, sem zona salva

# o que a fisica e a regra pedem, nao o video
MIN_ARCO = 8           # quadros de um voo: 0,27 s a 30 fps, a gravidade ja curva o arco
FOLGA = 4.0            # residuo, em sigmas do ponto, para o arco novo valer
CHI2_2_99 = 9.21       # portao do ponto seguinte: previsao do arco + ruido, 99% em 2 graus
VAO_S = 0.3            # buraco maximo entre o fim de um arco e o comeco do outro no mesmo toque
SALTO_PX = 45          # quanto a bola anda entre dois quadros: 30 m/s a 18 m da camera
LACUNA_S = 0.2         # falha de deteccao que o voo atravessa: o horizonte de predicao do I2
JANELA_S = 1.0         # pontos soltos guardados para achar o proximo arco
Z_JOGADOR = 0.6        # m; acima disso o contato e de jogador mesmo com 2 sigma de folga
D_BOLA = 0.21          # m; diametro da bola de volei (FIVB: 65-67 cm de circunferencia)
# o chao nao da energia a bola nem desvia o movimento no plano: ela volta mais devagar na
# vertical (restituicao < 1) e segue na mesma direcao, perdendo um pouco de velocidade
RESTITUICAO = (0.3, 1.0)
HORIZONTAL = (0.4, 1.0)    # velocidade no plano depois / antes, mesma direcao
BOLA_MORTA_S = 3.0     # bola no chao encerra o rally; o saque seguinte vem bem depois disso
# arco que desce e some sem voo depois: a regra do jogo desempata. bola tocada por jogador segue
# em jogo e volta a voar alto em menos de 1 s; bola no chao encerra o rally
CONFIRMA_S = 1.0
VZ_QUEDA = 3.0         # m/s: queda de verdade, nao bola rolando ou parada na mao
# a deteccao perde a bola rapida perto do chao; a queda que falta sai do arco: de 4 m de altura
# a -5 m/s ela chega ao chao em ~0,5 s, e quem decide se ela chegou e a regra do jogo
QUEDA_S = 0.6
SIGMA_CHAO_M = 4.5     # meia largura da quadra: ponto mais incerto que isso nao diz nem o lado
# FIVB: quadra mais zona livre (6,5 m no fundo, 5 m na lateral); alem dela a bola ja bateu em
# placa, banco ou arquibancada, e a marcacao nao e de linha
ZONA_LIVRE = ((-6.5, 24.5), (-5.0, 14.0))

Calibracao = namedtuple("Calibracao", "source_id versao K dist H rms_cm space_id largura altura")
# a quadra marcada no editor do b6, em metros (zonas.py)
Zona = namedtuple("Zona", "poligono erro_cm versao")


def medida_oficial(modalidade="quadra"):
    """a quadra da modalidade pela regra, para a camera sem zona salva"""
    x, y = QUADRAS[modalidade]
    return Zona(((0.0, 0.0), (x, 0.0), (x, y), (0.0, y)), 0.0, None)


def calibracao(ev):
    """envelope de ods.i3.calibration -> Calibracao"""
    p = ev["payload"]
    i = p["intrinsics"]
    K = np.array([[i["fx"], 0, i["cx"]], [0, i["fy"], i["cy"]], [0, 0, 1]], float)
    return Calibracao(ev["source_id"], ev["artifact_version"], K,
                      np.array(p["distortion"], float),
                      np.array(p["homography_px_to_m"], float), p["reprojection_rms_cm"],
                      p["reference_frame"]["space_id"], p.get("image_width"), p.get("image_height"))


def para_metros(cal, px):
    """6c: homography_px_to_m sai do pixel bruto, entao nao se corrige a distorcao antes"""
    v = cal.H @ np.array([px[0], px[1], 1.0])
    return tuple(v[:2] / v[2])


def banda_de_duvida_cm(rms_calib_cm, sigma_contato_cm, erro_zona_cm=0.0):
    """junta os erros de i3, do ponto de contato (do ajuste) e do desenho da zona num sigma"""
    return float(np.hypot(np.hypot(rms_calib_cm, sigma_contato_cm), erro_zona_cm))


def distancia_cm(ponto, poligono):
    """distancia ate a linha mais perto: positivo fora, negativo dentro"""
    x, y = ponto
    dentro, menor = False, float("inf")
    for (ax, ay), (bx, by) in zip(poligono, (*poligono[1:], poligono[0])):
        dx, dy = bx - ax, by - ay
        t = np.clip(((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy), 0.0, 1.0)
        menor = min(menor, float(np.hypot(x - (ax + t * dx), y - (ay + t * dy))))
        if (ay > y) != (by > y) and x < ax + (y - ay) * dx / dy:
            dentro = not dentro
    return (-menor if dentro else menor) * 100.0


def sigma_da_distancia_m(ponto, cov, poligono, h=1e-3):
    """erro da distancia ate a linha mais perto (o que decide dentro/fora), pela covariancia do
    ponto: g C g com g o gradiente da distancia. com uma camera so a profundidade e o eixo fraco;
    na linha que corre ao longo dela esse erro quase nao conta"""
    d = lambda x, y: distancia_cm((x, y), poligono) / 100.0
    x, y = ponto
    g = np.array([d(x + h, y) - d(x - h, y), d(x, y + h) - d(x, y - h)]) / (2 * h)
    return math.sqrt(max(float(g @ cov @ g), 0.0))


def arbitrar(ponto_m, sigma_cm, source_id, versao, track_id, instante, zona=None):
    """decide dentro ou fora pela zona; sem zona, pela medida oficial. se a banda cruza a linha, duvida"""
    poligono = zona.poligono if zona else CANTOS
    d_cm = distancia_cm(ponto_m, poligono)
    # eixo x ao longo dos 18 m, como no referencial do i3; a rede fica no meio da quadra
    rede_x = sum(p[0] for p in poligono) / len(poligono)
    banda = 2.0 * sigma_cm                            # banda de dois sigma
    veredito = "fora" if d_cm - banda > 0 else "dentro" if d_cm + banda < 0 else "duvida"
    return {"decisao_id": str(uuid.uuid4()), "veredito": veredito,
            "distancia_cm": round(d_cm, 1), "banda_cm": round(banda, 1),
            "lado": "A" if ponto_m[0] < rede_x else "B",
            "position_m": [round(ponto_m[0], 2), round(ponto_m[1], 2)], "track_id": track_id,
            "source_id": source_id, "artifact_version": versao,
            "zones_version": zona.versao if zona else None, "origem": "automatica",
            "operador": None, "veredito_automatico": None, "anulada": False,
            "instante": instante}


class Detector:
    """acha o toque da bola no chao numa camera, quadro a quadro

    a bola em jogo e a que voa como projetil: o arco atual fica com o ponto que ele preve, e
    os pontos soltos (outra bola, falso positivo, bola parada) so viram arco se voarem.
    """

    def __init__(self):
        self._cam, self._versao = None, None
        self._rng = np.random.default_rng(0)            # sorteio da incerteza, reproduzivel
        self._rng_v = np.random.default_rng(1)          # o do V a parte: nao mexe nos sorteios do 3D
        self.zerar()

    def zerar(self):
        """sessao nova: os arcos e pontos da anterior nao valem mais"""
        self.arco, self.anterior, self.soltos, self.morta_ate = None, None, [], -math.inf
        self.pendente = None                             # (instante, decisao, arco) a confirmar
        # quique na imagem: cadeias de pontos medidos ({"pts", "visto": fundo do ultimo V}), o ultimo V
        # no chao (instante, decisao) e o ultimo contato que o 3D mediu como jogador
        self.trilhas, self.v_pendente, self.toque_3d = [], None, -math.inf
        self.chao_v = []                                 # (instante, ponto, cov) dos V no chao recentes
        self.toque_ar = -math.inf                        # ultimo V que o tamanho da bola pos no ar
        self.t_lance = None

    def quadro(self, cal, t_s, pontos, zona=None):
        """pontos: [(track_id, point_px bruto[, info])] da bola neste quadro, t_s em segundos epoch;
        info (do I2): predicted, bbox, confidence. devolve a decisao quando um contato no chao se
        confirma, senao None"""
        if cal.versao != self._versao:
            self._cam, self._versao = Camera(cal), cal.versao
            self.zerar()
        cam = self._cam
        pontos = [(p[0], p[1], p[2] if len(p) > 2 else None) for p in pontos]
        obs = [(t_s, *cam.pixel(px), tid) for tid, px, _ in pontos]
        if self.arco is not None and obs:
            erro, o = min((self.arco.distancia(t_s, np.array(o[1:3])), o) for o in obs)
            if erro <= CHI2_2_99:                              # dentro da previsao do arco
                self.arco = Arco(cam, self.arco.obs + [o], partida=self.arco)
                obs.remove(o)
        self.soltos = [o for o in self.soltos + obs if t_s - o[0] <= JANELA_S]
        if self.arco is not None and t_s - self.arco.fim > LACUNA_S:
            self.anterior, self.arco = self.arco, None          # sem ponto alem da lacuna: acabou
        decisao = None
        if self.arco is None:
            novo = self._novo_arco(cam)
            if novo is not None and self.pendente is not None and novo.inicio - self.pendente[2].fim <= VAO_S:
                # voo logo depois do contato em espera: rebote do chao ou toque de jogador? o
                # teste de quique dos dois arcos decide; quique fechado vira lance na hora
                guardado, self.pendente = self.pendente, None
                decisao = self._decidir(cal, zona, *contato(guardado[2], novo), guardado[2], novo)
                visto = guardado[2]
                if decisao is None and visto.em(visto.fim)[2] < Z_JOGADOR:
                    self.pendente = guardado                 # inconclusivo: segue a regra do jogo
                # senao a bola voltou a voar de onde um jogador alcanca: toque, nao chao
            if novo is not None:
                if self.anterior is not None and novo.inicio - self.anterior.fim <= VAO_S:
                    decisao = self._decidir(cal, zona, *contato(self.anterior, novo),
                                            self.anterior, novo)
                    self.anterior = None
                self.arco = novo
        if self.anterior is not None and t_s - self.anterior.fim > VAO_S:
            decisao = decisao or self._chegou_ao_chao(cal, zona, self.anterior)
            self.anterior = None
        a = self.arco
        if self.pendente is not None and a is not None and a.inicio > self.pendente[2].fim:
            # voo novo subindo com certeza depois do contato: alguem tocou a bola. a altura de um
            # voo jovem e mal medida, a velocidade vertical menos (o erro vai na profundidade);
            # conferido a cada quadro, porque a incerteza cai enquanto o voo cresce
            if a.theta[5] - 2 * math.sqrt(max(a.cov[5, 5], 0.0)) > 1.0:
                self.pendente = None                         # a bola estava em jogo
        if self.pendente is not None and t_s - self.pendente[0] > CONFIRMA_S and decisao is None:
            if self.toque_ar >= self.pendente[0] - QUEDA_S:
                self.pendente = None                     # o arco que sumia acabou na mao de alguem
            else:
                t_c, decisao, _ = self.pendente           # a bola nao voltou ao jogo: foi o chao
                self.pendente, self.morta_ate, self.t_lance = None, t_c + BOLA_MORTA_S, t_c
        return self._quique_na_imagem(cal, zona, t_s, pontos, decisao)

    def _quique_na_imagem(self, cal, zona, t_s, pontos, decisao):
        """o V de cada rastro. o V nao cria lance: ele ve que a bola tocou o chao, mas nao se ela estava
        em jogo (o sacador quicando a bola, a bola morta rolando tambem fazem V no chao). quando o 3D
        decide um contato, o V visto ali troca o ponto e a banda pelos do bico, que sao os do pixel no
        chao; e o V que o tamanho da bola poe no ar e um toque, que tira a bola do chao no 3D tambem.
        devolve a decisao do quadro"""
        # a bola pelo movimento, como no 3D, e nao pelo track_id: o I2 perde o rastro justo no quique,
        # onde a direcao muda de repente, e abre outro
        self.trilhas = [c for c in self.trilhas if t_s - c["pts"][-1][0] <= JANELA_S]
        for c in self.trilhas:
            c["pts"] = [p for p in c["pts"] if t_s - p[0] <= JANELA_S]
        for tid, px, info in pontos:
            if not info or info.get("predicted"):
                # ponto inventado pelo I2 entortaria o V; sem o I2 do quadro nao se sabe qual e
                continue
            caixa = info.get("bbox")
            w = min(caixa[2] - caixa[0], caixa[3] - caixa[1]) if caixa else None
            perto = [(math.hypot(px[0] - c["pts"][-1][1], px[1] - c["pts"][-1][2]), k) for k, c in enumerate(self.trilhas)
                     if 0 < t_s - c["pts"][-1][0] <= VAO_S       # o buraco do contato, onde a bola some
                     and math.hypot(px[0] - c["pts"][-1][1], px[1] - c["pts"][-1][2]) <= SALTO_PX * 30 * (t_s - c["pts"][-1][0]) + 2]
            if perto:
                c = self.trilhas[min(perto)[1]]
            else:
                c = {"pts": [], "visto": -math.inf}
                self.trilhas.append(c)
            c["pts"].append((t_s, px[0], px[1], w, tid))
            tr = c["pts"]
            j = achar_v([p[:3] for p in tr], c["visto"])
            if j is None:
                continue
            c["visto"] = tr[j][0]
            tid = tr[j][4]
            bico = bico_do_v([p[:3] for p in tr], j, self._rng_v)
            if bico is None:
                continue
            t_c, px_c, sorteios = bico
            X = np.array([*para_metros(cal, px_c), 0.0])
            no_ar = self._no_ar(cal, X, tr, t_c)
            if no_ar:
                # toque de jogador: a bola esta em jogo, e o V que esperava nao era o chao
                if self.v_pendente is not None and self.v_pendente[0] < t_c:
                    self.v_pendente = None
                self.toque_ar = max(self.toque_ar, t_c)  # e o pendente do 3D, se vier, cai na confirmacao
                continue
            if len(sorteios) < 3:
                continue
            cov = np.zeros((3, 3))
            cov[:2, :2] = np.cov(np.array([para_metros(cal, s) for s in sorteios]).T)
            if self._quicada(t_c, X, cov):
                continue
            if self.v_pendente is not None and t_s - self.v_pendente[0] <= CONFIRMA_S + QUEDA_S:
                continue                                  # fica o primeiro V no chao do contato
            d = self._montar(cal, zona, t_c, X, cov, 0.0, tid)
            if d is not None:
                # sozinho (sem o 3D) so com a caixa: sem ela nada separa manchete rente de chao
                self.v_pendente = (t_c, d | {"metodo": "v_imagem"}, no_ar is False)
        v = self.v_pendente
        if v is not None and abs(self.toque_3d - v[0]) <= VAO_S:
            self.v_pendente = v = None                    # o 3D mediu o contato no ar: jogador
        if v is not None and decisao is not None and abs(self.t_lance - v[0]) <= QUEDA_S:
            # o 3D decidiu o contato que o V viu no chao: vale o ponto do bico. QUEDA_S: o voo que some
            # poe o chao no fim da queda que ele extrapola
            self.v_pendente = None
            return v[1]
        if v is not None and decisao is None and t_s - v[0] > CONFIRMA_S + QUEDA_S:
            if self.pendente is not None and abs(self.pendente[0] - v[0]) <= QUEDA_S:
                return None                               # o 3D ainda decide esse contato
            self.v_pendente = None
            if v[2] and v[0] >= self.morta_ate:
                # o 3D nao viu, o V viu a bola no chao e ninguem tocou depois. mas o V nao sabe se a bola
                # estava em jogo (bola morta, chutada ou rolando, tambem quica): duvida, que nao soma
                # ponto sozinha, com o ponto do bico e o que a imagem diz, para o arbitro decidir
                self.morta_ate, self.pendente = v[0] + BOLA_MORTA_S, None
                return v[1] | {"veredito": "duvida", "veredito_imagem": v[1]["veredito"],
                               "motivo": "Quique visto só na imagem: confirme se a bola estava em jogo."}
        return decisao

    def _quicada(self, t_c, X, cov):
        """quique no mesmo lugar de outro ha pouco (BOLA_MORTA_S): bola quicada por alguem, como o sacador,
        e nao fim de rally. a bola em jogo chega ao chao vinda de um voo, e o quique seguinte cai longe; a
        quicada volta ao mesmo ponto. mesmo lugar: dentro de 3 sigma das duas incertezas. a bola fica morta
        enquanto isso continua"""
        self.chao_v = [c for c in self.chao_v if t_c - c[0] <= BOLA_MORTA_S] + [(t_c, X, cov)]
        for t0, X0, c0 in self.chao_v[:-1]:
            sigma = math.sqrt(np.linalg.eigvalsh(cov[:2, :2]).max() + np.linalg.eigvalsh(c0[:2, :2]).max())
            if np.hypot(*(X[:2] - X0[:2])) <= 3 * sigma:
                if self.v_pendente is not None and self.v_pendente[0] <= t_c:
                    self.v_pendente = None
                self.morta_ate = max(self.morta_ate, t_c + BOLA_MORTA_S)
                return True
        return False

    def _no_ar(self, cal, X, tr, t_c):
        """o tamanho da bola no V diz que o contato foi no ar (None sem caixa)? no raio da camera, a bola a uma
        fracao k da profundidade do ponto no chao esta a H (1 - k) de altura; k sai da caixa (bola de
        21 cm) e o erro do pixel da caixa; jogador so com folga de 2 sigma acima de Z_JOGADOR"""
        ws = [p[3] for p in sorted(tr, key=lambda p: abs(p[0] - t_c))[:2 * V_LADO] if p[3]]
        if not ws:
            return None                                   # sem caixa (sem I2): nao sabe
        w = float(np.median(ws))
        prof_chao = (self._cam.P @ np.append(X, 1.0))[2]
        k = cal.K[0, 0] * D_BOLA / w / prof_chao          # profundidade da bola / do ponto no chao
        H = self._cam.centro[2]
        sigma_z = H * k * SIGMA_PX / w / math.sqrt(len(ws))
        return bool(H * (1 - k) - 2 * sigma_z > Z_JOGADOR)    # bool do python: quem chama testa `is False`

    def _novo_arco(self, cam):
        """o voo mais longo nos pontos soltos: encadeia quadro a quadro e ajusta"""
        cadeias = []
        for o in sorted(self.soltos):
            for c in cadeias:
                u = c[-1]
                dt = o[0] - u[0]
                # o voo atravessa falha curta de deteccao: liga se cabe na velocidade da bola
                if 0 < dt <= LACUNA_S and math.hypot(o[1] - u[1], o[2] - u[2]) <= SALTO_PX * 30 * dt + 2:
                    c.append(o)
                    break
            else:
                cadeias.append([o])
        agora = max((o[0] for o in self.soltos), default=None)
        for c in sorted(cadeias, key=len, reverse=True):
            if len(c) < MIN_ARCO:
                break
            if c[-1][0] != agora:
                continue                                         # nao cresceu: ja foi tentada
            passos = [math.hypot(b[1] - a[1], b[2] - a[2]) for a, b in zip(c, c[1:])]
            if np.median(passos) < 2:                          # parada nao voa
                continue
            if not _parece_parabola(c):
                continue                                         # mistura de objetos: nem ajusta
            arco = Arco(cam, c)
            for _ in range(3):
                if arco.res.max() <= FOLGA * SIGMA_PX or len(arco.obs) <= MIN_ARCO:
                    break
                pior = int(np.argmax(arco.res))                  # ponto previsto, outro objeto
                arco = Arco(cam, arco.obs[:pior] + arco.obs[pior + 1:])
            if arco.res.max() <= FOLGA * SIGMA_PX and _plausivel(arco):
                usados = set(map(id, arco.obs))
                self.soltos = [o for o in self.soltos if id(o) not in usados]
                return arco
        return None

    def _decidir(self, cal, zona, t_c, X, cov, desencontro, a, b):
        """contato entre dois arcos: chao se a altura cabe em z = 0 e o voo depois e um quique"""
        if desencontro > 3 * math.sqrt(np.trace(cov)) + 0.3:
            return None                                          # os arcos nao se encontram
        t_c, X, cov, v_antes, v_depois = contato_conjunto(self._cam, a, b)
        if not (v_antes[2] < 0 < v_depois[2]):
            return None                                          # no chao a bola desce e volta
        if not quique_possivel(cov, v_antes, v_depois, RESTITUICAO, HORIZONTAL)[0]:
            self.toque_3d = t_c
            return None                                          # mao de jogador, nao chao
        altura, sigma_z = X[2], math.sqrt(max(cov[2, 2], 0.0))
        t_c, X, cov, *_ = contato_conjunto(self._cam, a, b, no_chao=True)
        return self._lance(cal, zona, t_c, X, cov[:3, :3], sigma_z, altura=altura)

    def _chegou_ao_chao(self, cal, zona, a):
        """arco que desce e some sem outro depois: chao se o fim dele ja esta em z = 0"""
        t_g = chegada_ao_chao(a)
        if t_g is None or not (a.fim - 0.05 <= t_g <= a.fim + QUEDA_S) or a.vz(t_g) > -VZ_QUEDA:
            return None
        # no contato a bola esta no chao: o pixel que o arco preve nesse instante fixa o ponto
        # (raio do pixel com z = 0, como a homografia da 6c); a profundidade do arco, o eixo
        # fraco de uma camera so, nao entra. a incerteza no chao vem da do pixel
        cam = self._cam

        def no_chao(theta):
            arco = copy.copy(a)
            arco.theta = theta
            t = chegada_ao_chao(arco)
            return None if t is None else cam.raio_na_altura(cam.projetar(arco.em(t)), 0.0)

        X = no_chao(a.theta)
        # o instante de chegada tambem e incerto, e a bola anda rapido: a incerteza no chao sai
        # dos parametros do arco sorteados pela covariancia do ajuste
        sorteios = [no_chao(th) for th in self._rng.multivariate_normal(a.theta, a.cov, 64)]
        pontos = np.array([x for x in sorteios if x is not None])
        cov = np.zeros((3, 3))
        cov[:2, :2] = np.cov(pontos[:, :2].T) + SIGMA_PX ** 2 * np.eye(2) * 1e-4
        sigma_z = math.sqrt(max(a.cov_em(a.fim)[2, 2], 0.0))
        cov[2, 2] = sigma_z ** 2
        return self._lance(cal, zona, t_g, X, cov, sigma_z, altura=a.em(a.fim)[2], pode_esperar=True)

    def _lance(self, cal, zona, t_c, X, cov, sigma_z, altura=None, pode_esperar=False):
        altura = X[2] if altura is None else altura
        if not pode_esperar:
            # dois arcos: a altura do contato e medida, e tem que separar chao de jogador (1 sigma
            # abaixo da altura de toque) com o chao (z = 0) cabendo nela
            if not (sigma_z < Z_JOGADOR and abs(altura) < 2 * sigma_z + 0.1 and altura < Z_JOGADOR):
                if sigma_z < Z_JOGADOR and altura - 2 * sigma_z > Z_JOGADOR:
                    self.toque_3d = t_c                  # contato medido no ar: jogador
                return None
        # arco unico: a altura do fim do voo nao separa chao de manchete rente; quem separa e a
        # regra do jogo, na espera (pendente)
        if t_c < self.morta_ate or self.pendente is not None:
            return None                                          # quique seguinte do mesmo rally
        tid = (self.arco or self.anterior).obs[-1][3] if (self.arco or self.anterior) else None
        d = self._montar(cal, zona, t_c, X, cov, altura, tid)
        if d is None:
            return None
        if pode_esperar:
            # arco unico: sem o voo depois do toque nao ha teste de quique, a regra do jogo
            # desempata (a altura sozinha nao separa o chao de uma manchete rente)
            self.pendente = (t_c, d, self.anterior)
            return None
        self.morta_ate, self.t_lance = t_c + BOLA_MORTA_S, t_c
        return d

    def _montar(self, cal, zona, t_c, X, cov, altura, tid):
        """o lance do contato X (cov do ponto no chao), ou None se o ponto nao diz nem o lado ou cai
        fora do ginasio"""
        if math.sqrt(max(np.linalg.eigvalsh(cov[:2, :2]).max(), 0.0)) > SIGMA_CHAO_M:
            return None
        if not all(lo <= v <= hi for v, (lo, hi) in zip(X[:2], ZONA_LIVRE)):
            return None
        sigma_d_cm = 100 * sigma_da_distancia_m(X[:2], cov[:2, :2], zona.poligono if zona else CANTOS)
        sigma = banda_de_duvida_cm(cal.rms_cm, sigma_d_cm, zona.erro_cm if zona else 0.0)
        instante = datetime.fromtimestamp(t_c, timezone.utc).isoformat(timespec="milliseconds")
        return arbitrar((float(X[0]), float(X[1])), sigma, cal.source_id, cal.versao, tid,
                        instante.replace("+00:00", "Z"), zona) | {
            "altura_contato_m": round(float(altura), 2), "metodo": "arco_3d",
            "point_px": [round(float(v), 1) for v in self._cam.bruto(self._cam.projetar(np.asarray(X, float)))]}


def _parece_parabola(cadeia, descartes=3):
    """teste barato antes do ajuste 3D: na imagem, um voo de ate ~1 s e quase uma parabola
    no tempo. folga larga (a perspectiva entorta um pouco) e os mesmos 3 pontos que o ajuste
    pode descartar; o que nao passa nisso nao passaria no ajuste 3D"""
    obs = np.array([o[:3] for o in cadeia])
    t = obs[:, 0] - obs[0, 0]
    erro = np.hypot(*(obs[:, k] - np.polyval(np.polyfit(t, obs[:, k], 2), t) for k in (1, 2)))
    return int((erro > 3 * FOLGA * SIGMA_PX).sum()) <= descartes


def _plausivel(arco):
    """o arco precisa ser um voo possivel dentro do ginasio"""
    if np.linalg.norm(arco.theta[3:6]) > VEL_MAX:
        return False
    for t in (arco.inicio, arco.fim):
        X = arco.em(t)
        if not all(lo <= v <= hi for v, (lo, hi) in zip(X, GINASIO)):
            return False
    return True


# quique na imagem (o "V"): no contato a bola esta no chao, z = 0, e o pixel dela vai ao chao pela
# homografia do i3 (6c), sem o 3D de uma camera so, que falha justamente no voo curto e rapido perto
# do chao. o V e a bola descendo na imagem e passando a subir, com pontos medidos dos dois lados
V_PONTOS = 3           # pontos medidos de cada lado do fundo: o minimo para uma reta com folga
V_LADO = 4             # pontos de cada lado na reta do bico: ~0,13 s, a curva da gravidade fica no ruido


def achar_v(trilha, depois_de=-math.inf):
    """trilha: [(t, u, v)] medidos de um rastro, em ordem de t. indice do fundo do V mais recente
    depois de `depois_de`: o ponto mais baixo na imagem num trecho de VAO_S para cada lado, com
    V_PONTOS medidos de cada lado e os dois lados mais fundos que o ruido; None se nao ha"""
    for j in range(len(trilha) - V_PONTOS - 1, V_PONTOS - 1, -1):
        t, _, v = trilha[j]
        if t <= depois_de:
            break
        antes = [p for p in trilha[:j] if t - p[0] <= VAO_S]
        depois = [p for p in trilha[j + 1:] if p[0] - t <= VAO_S]
        # quadro repetido (video convertido) faz platô no fundo: o primeiro ponto dele e o fundo
        if (len(antes) < V_PONTOS or len(depois) < V_PONTOS or any(p[2] >= v for p in antes)
                or any(p[2] > v for p in depois)):
            continue
        if min(v - min(p[2] for p in antes), v - min(p[2] for p in depois)) >= 3 * SIGMA_PX:
            return j
    return None


def _reta(pts):
    """u(t) e v(t) de minimos quadrados: (t medio, [a, b] de u, [a, b] de v, covariancia de [a, b],
    soma dos residuos). o ruido e o do pixel, ou o residuo se o trecho curva mais que isso"""
    t = np.array([p[0] for p in pts])
    tm = t.mean()
    X = np.column_stack([np.ones_like(t), t - tm])
    pu, ru = np.linalg.lstsq(X, np.array([p[1] for p in pts]), rcond=None)[:2]
    pv, rv = np.linalg.lstsq(X, np.array([p[2] for p in pts]), rcond=None)[:2]
    res = float((ru.sum() if ru.size else 0.0) + (rv.sum() if rv.size else 0.0))
    s2 = max(SIGMA_PX ** 2, res / max(2 * len(pts) - 4, 1))
    return tm, pu, pv, s2 * np.linalg.inv(X.T @ X), res


def _cruzar(rd, ra, pud, pvd, pua, pva):
    """instante e pixel onde o v da descida encontra o v da subida"""
    (td, *_), (ta, *_) = rd, ra
    dv = pvd[1] - pva[1]
    if dv <= 0:
        return None                                       # nao desce e sobe
    t = (pva[0] - pvd[0] + pvd[1] * td - pva[1] * ta) / dv
    u = (pud[0] + pud[1] * (t - td) + pua[0] + pua[1] * (t - ta)) / 2
    return t, np.array([u, pvd[0] + pvd[1] * (t - td)])


def bico_do_v(trilha, j, rng, n=64):
    """o contato no fundo j do V: retas de V_LADO pontos de cada lado (o fundo fica do lado que
    ajusta melhor), cruzadas entre o ultimo ponto da descida e o primeiro da subida. devolve
    (instante, pixel bruto, n sorteios do pixel pela incerteza das retas) ou None"""
    melhor = None
    # meio quadro de folga: quando o contato cai num quadro, o fundo e o proprio contato e o ruido
    # poe o cruzamento das retas um pouco alem dele
    folga = 0.5 * float(np.median(np.diff([p[0] for p in trilha])))
    for corte in (j, j + 1):                             # o fundo no lado da subida ou da descida
        desc, asc = trilha[max(0, corte - V_LADO):corte], trilha[corte:corte + V_LADO]
        if len(desc) < 2 or len(asc) < 2:
            continue
        rd, ra = _reta(desc), _reta(asc)
        bico = _cruzar(rd, ra, rd[1], rd[2], ra[1], ra[2])
        if bico is None or not desc[-1][0] - folga <= bico[0] <= asc[0][0] + folga:
            continue
        if melhor is None or rd[4] + ra[4] < melhor[0]:
            melhor = (rd[4] + ra[4], bico, rd, ra)
    if melhor is None:
        return None
    _, (t_c, px), rd, ra = melhor
    sorteios = []
    for _ in range(n):
        lado = [(rng.multivariate_normal(r[1], r[3]), rng.multivariate_normal(r[2], r[3])) for r in (rd, ra)]
        b = _cruzar(rd, ra, *lado[0], *lado[1])
        if b is not None:
            sorteios.append(b[1])
    return t_c, px, np.array(sorteios)
