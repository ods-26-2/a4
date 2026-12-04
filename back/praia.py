"""a bola 3D por quadro no volei de areia, com uma camera so

cada deteccao da bola da a direcao dela (o raio do pixel) e a distancia (o tamanho: a bola de 21 cm vista
com largura w esta a f * 0,21 / w da camera). sozinha, a distancia pelo tamanho erra 10 a 20%; o filtro
junta os quadros com a gravidade, que amarra a profundidade do voo. o estado e posicao e velocidade com
incerteza, e sem deteccao ele preve pela fisica ate PERDE_S. a bola que foge da previsao por FALHAS
quadros seguidos mudou de voo (toque): o filtro recomeca dali e guarda o contato.

na areia a bola nao quica: quando a previsao chega ao chao, ela para ali (no_chao). vista parada, o ponto
no chao sai do pe da caixa pela homografia do I3 (6c), como o juiz olhando a marca.
"""
import math
from datetime import datetime, timezone

import numpy as np

from arbitragem import arbitrar, banda_de_duvida_cm, distancia_cm, para_metros
from toques import JANELA_S as TOQUE_JANELA_S, NMS_S, QUEBRA_DIAM_S, alcance, altura_no_corpo, quebra, tipo
from trajetoria import C0, Camera, _expoentes, voo

D_BOLA = 0.21
G = np.array([0.0, 0.0, -9.81])
SIGMA_PX = 2.5          # centro da caixa: borrao e caixa folgada
SIGMA_TAMANHO = 0.2     # largura da caixa, em fracao da prevista: a do COCO erra 5-20%
SIGMA_ACEL = 1.0        # m/s2 que a gravidade e o arrasto (C0 do trajetoria) nao explicam: efeito e arrasto
                        # de bola rapida. na areia o rally e de toques lentos; o saque rapido e a excecao
SIGMA_V0 = 10.0         # m/s: a velocidade de uma bola que acabou de aparecer e desconhecida
PORTA = 16.0            # chi2 (2 graus) do pixel contra a previsao: 4 sigmas
FALHAS = 2              # quadros seguidos fora da previsao: outro voo
PERDE_S = 0.5           # sem deteccao por mais que isso, a previsao ja nao diz onde a bola esta
CHAO_RAIO_M = 1.0       # parada na areia: a deteccao cujo pe cai a ate isso de onde ela caiu e a mesma bola
CHAO_SALTO_DIAM = 10    # a primeira vista no chao: a ate isso (em diametros da bola) de onde ela foi vista por
                        # ultimo, NA IMAGEM. a chegada prevista no chao erra a profundidade; o pixel, nao
PARADA_DIAM = 0.5       # ja esta no chao: na vertical da imagem anda menos que isso (em diametros) de um quadro
                        # para o outro. caindo (ou subindo), anda ~1 diametro por quadro; parada ou rolando, quase nada


class Bola3D:
    def __init__(self, cal):
        self.cal, self.cam = cal, Camera(cal)
        self.f = float(cal.K[0, 0])
        self.x = self.P = None
        self.t = self.visto = None
        self.falhas, self.no_chao = 0, False
        self.ancora = None                          # onde a bola parada foi vista no chao pela primeira vez
        self.ultimo_px = None                       # (u, v, largura) da ultima deteccao aceita
        self.px_anterior = None                     # a deteccao mais perto da bola no quadro anterior, aceita ou nao
        self.contatos = []                          # (t, X) onde a bola mudou de voo

    def _medida(self, X):
        """(u, v) sem distorcao e a largura da bola em px, vistos de X. a medida e a largura, nao a
        distancia: o erro do detector e na caixa, e pesar pela distancia medida puxa a bola para perto"""
        u, v = self.cam.projetar(X)
        return np.array([u, v, self.f * D_BOLA / np.linalg.norm(X - self.cam.centro)])

    def _jacobiano(self, X, h=1e-4):
        m0, J = self._medida(X), np.zeros((3, 6))
        for k in range(3):
            d = np.zeros(3)
            d[k] = h
            J[:, k] = (self._medida(X + d) - m0) / h
        return J

    def _z(self, c):
        """(u, v, largura) bruto -> (u, v) sem distorcao e a largura"""
        u, v = self.cam.pixel((c[0], c[1]))
        return np.array([u, v, max(float(c[2]), 1.0)])

    def _iniciar(self, t, z):
        dist = self.f * D_BOLA / z[2]               # a distancia pelo tamanho
        d = np.linalg.solve(self.cam.P[:, :3], np.array([z[0], z[1], 1.0]))
        d /= np.linalg.norm(d)                      # o raio do pixel, para a frente da camera
        ao_longo = np.outer(d, d)
        lateral = (SIGMA_PX * dist / self.f) ** 2
        Pp = (SIGMA_TAMANHO * dist) ** 2 * ao_longo + lateral * (np.eye(3) - ao_longo)
        X = self.cam.centro + d * dist
        if X[2] < D_BOLA / 2:                       # o tamanho a pos embaixo da areia: fica no raio, no chao
            X = self.cam.raio_na_altura((z[0], z[1]), D_BOLA / 2)
        self.x = np.r_[X, 0.0, 0.0, 0.0]
        self.P = np.block([[Pp, np.zeros((3, 3))], [np.zeros((3, 3)), SIGMA_V0 ** 2 * np.eye(3)]])
        self.t = self.visto = t
        self.falhas, self.no_chao = 0, False

    def _prever(self, t):
        dt = t - self.t
        if dt <= 0:
            return
        self.t = t
        if self.no_chao:                            # parada na areia: so a incerteza cresce (rolando)
            self.P = self.P + np.diag([0.25 * dt] * 3 + [1.0] * 3)
            return
        # o mesmo voo com arrasto do 3D do A4 (trajetoria.voo, c = C0)
        E1 = float(_expoentes(C0, np.array([dt]))[0][0])
        F = np.eye(6)
        F[:3, 3:] = E1 * np.eye(3)
        F[3:, 3:] = math.exp(-C0 * dt) * np.eye(3)
        X, V = voo(self.x[:3], self.x[3:], C0, dt)
        self.x = np.r_[X[0], V[0]]
        I = np.eye(3)
        Q = SIGMA_ACEL ** 2 * np.block([[dt ** 4 / 4 * I, dt ** 3 / 2 * I], [dt ** 3 / 2 * I, dt ** 2 * I]])
        self.P = F @ self.P @ F.T + Q
        if self.x[2] < D_BOLA / 2 and self.x[5] < 0:  # chegou na areia descendo: a bola nao quica, para
            self.x[2], self.x[3:] = D_BOLA / 2, 0.0
            self.no_chao, self.ancora = True, None

    def _distancia(self, z):
        """chi2 do pixel medido contra a previsao, e o que o filtro precisa para corrigir"""
        H = self._jacobiano(self.x[:3])
        previsto = self._medida(self.x[:3])
        y = z - previsto
        S = H @ self.P @ H.T + np.diag([SIGMA_PX ** 2, SIGMA_PX ** 2, (SIGMA_TAMANHO * previsto[2]) ** 2])
        return float(y[:2] @ np.linalg.solve(S[:2, :2], y[:2])), H, y, S

    def quadro(self, t, candidatos):
        """candidatos: [(u, v, largura)] da bola neste quadro, em px brutos, o mais provavel primeiro.
        devolve o estado ({"X", "V", "sigma_m", "visto", "no_chao"}) ou None sem bola"""
        zs = [self._z(c) for c in candidatos]
        if self.x is not None:
            self._prever(t)
            if t - self.visto > PERDE_S:
                self.x = None                       # previsao velha demais: bola perdida
        usado = None
        if self.x is None:
            if not zs:
                return None
            self._iniciar(t, zs[0])
            usado = 0
        elif zs and self.no_chao:
            # parada na areia: a altura e conhecida, entao a posicao e o pe da caixa pela homografia (exata). a
            # mesma bola fica perto de onde caiu (a ancora: a comparacao com a ultima posicao deixaria a bola
            # "andar" atras da que sobe); a que sobe (defesa, alguem pegou) projeta longe no chao
            chao = [np.array(para_metros(self.cal, (c[0], c[1] + c[2] / 2))) for c in candidatos]
            if self.ancora is None and self.ultimo_px is not None:
                # ainda nao vista no chao: a mesma bola e a deteccao perto, na imagem, de onde ela foi vista por
                # ultimo (a chegada prevista em metros pode estar metros longe se o tamanho enganou a distancia)
                u0, v0, w0 = self.ultimo_px
                k = min(range(len(candidatos)), key=lambda i: math.hypot(candidatos[i][0] - u0, candidatos[i][1] - v0))
                u, v, w = candidatos[k]
                perto = math.hypot(u - u0, v - v0) <= CHAO_SALTO_DIAM * max(w0, w)
                # e so no chao se ja nao cai: a bola ainda caindo (o filtro achou cedo que chegou) desce na imagem
                a = self.px_anterior
                parada = a is not None and abs(v - a[1]) <= PARADA_DIAM * max(w, a[2])
                self.px_anterior = candidatos[k]
                perto = perto and parada
            else:
                ref = self.ancora if self.ancora is not None else self.x[:2]
                k = min(range(len(chao)), key=lambda i: np.linalg.norm(chao[i] - ref))
                perto = np.linalg.norm(chao[k] - ref) <= CHAO_RAIO_M
            if perto:
                self.x[:2], self.visto, self.falhas, usado = chao[k], t, 0, k
                if self.ancora is None:
                    self.ancora = chao[k]
            else:
                self.falhas += 1
                if self.falhas >= FALHAS:           # saiu do chao: outro voo
                    self.contatos.append((self.t, self.x[:3].copy()))
                    self._iniciar(t, zs[k])
                    usado = k
        elif zs:
            dists = [self._distancia(z) for z in zs]
            k = min(range(len(zs)), key=lambda i: dists[i][0])
            m2, H, y, S = dists[k]
            if m2 <= PORTA:
                Kg = self.P @ H.T @ np.linalg.inv(S)
                self.x = self.x + Kg @ y
                self.P = (np.eye(6) - Kg @ H) @ self.P
                self.visto, self.falhas, usado = t, 0, k
            else:
                self.falhas += 1
                if self.falhas >= FALHAS:           # outro voo: um toque mudou a bola de caminho
                    self.contatos.append((self.t, self.x[:3].copy()))
                    self._iniciar(t, zs[k])
                    usado = k
        if usado is not None:
            self.ultimo_px = tuple(candidatos[usado])
            if not self.no_chao:
                self.px_anterior = self.ultimo_px
        if self.no_chao and usado is not None and self.visto == t:
            # chegou no chao neste quadro: o pe da caixa vai ao chao pela homografia, como o juiz olhando a marca
            u, v, w = candidatos[usado]
            self.x[:2] = para_metros(self.cal, (u, v + w / 2))
            self.x[2] = D_BOLA / 2
        return {"X": [round(float(v), 3) for v in self.x[:3]], "V": [round(float(v), 2) for v in self.x[3:]],
                "sigma_m": round(math.sqrt(max(float(np.linalg.eigvalsh(self.P[:3, :3]).max()), 0.0)), 2),
                "visto": usado is not None, "usado": usado, "no_chao": self.no_chao}


# o rally na areia. o lance sai da QUEDA VISTA NA IMAGEM: a bola desce na imagem e para de descer (parada ou
# rolando), fora da mao de um jogador; o ponto e o pe dela nesse quadro pela homografia do I3 (6c), exato no chao,
# e o instante e o desse quadro. a previsao do voo 3D (uma camera so) nao decide lance: queda que ninguem viu fica
# com o arbitro. a bola 3D so diz se a bola passou por cima da rede (o saque abre o rally) e desenha o campinho.
# medidas em diametros da propria bola por segundo, pela caixa: nao dependem da distancia da camera
REDE_Z = 1.43          # m: por cima da rede (rede de 1 m com o topo a 2,43); por baixo e bola passada entre rallies
DESCE_DIAM_S = 8.0     # descendo na imagem mais rapido que isso: caindo (~1,7 m/s; uma queda passa de 5 m/s)
PARADA_DIAM_S = 4.0    # parou de descer: na vertical, mais devagar que isso (rolando na areia fica bem abaixo)
ANTES_S, DEPOIS_S = 0.2, 0.15  # a descida antes do quadro da queda e a parada depois dele
ANTES_BORRAO_S = 0.5   # cortada: da mao do atacante a areia leva ate ~0,5 s (diagonal longa), e o meio e borrao
NIVEL_DIAM = 0.4       # o quadro da queda esta no nivel do chao: a mediana dos seguintes fica no maximo isso abaixo
                       # dele (o tremido da caixa e ~0,2 diametro; a bola ainda a 20 cm do chao fica ~0,5 acima)
PASSO_CHAO_DIAM = 3.0  # do quadro da queda para o seguinte a bola anda no maximo isso (~19 m/s): bateu na areia
FAIXA_DIAM = 1.0       # parada: na janela depois da queda a bola fica nessa faixa vertical (o V de uma defesa, que
                       # desce e sobe, tem reta quase plana mas passa de 3 diametros)
PERTO_DIAM = 10        # a defesa (bola subindo rapido logo depois) e perto da queda, na imagem
PES_FRACAO = 0.25      # a bola na caixa de um jogador e na mao dele se esta acima do quarto de baixo (os pes)
PERTO_S = 0.1          # jogador perto da queda: em algum quadro a ate isso dela (a caixa da pessoa pisca)
MAO_S = 0.07           # na mao: no quadro da queda ou num vizinho (ate 2 quadros, a caixa pisca)
REDE_DIAM = 2.0        # perto da rede na imagem (a bola pode bater na fita): ate isso da linha da rede
ZONA_LIVRE_M = 3.0     # a regra da praia: 3 m de area de jogo em volta da quadra. alem disso (placas, gandula, bola
                       # reserva) a bola parada nao e lance: e fora obvia, o arbitro marca, e quase sempre e bola morta
EM_PE = 1.3            # caixa de jogador em pe: altura pelo menos isso vezes a largura (deitado nao segura a bola)
SALTO_DIAM = 6         # a trilha da imagem segue a deteccao mais perto de onde a bola deve estar (a ultima posicao
                       # mais a velocidade dela), ate isso por quadro
DESCE_RAPIDA_DIAM_S = 16.0  # descida rapida (cortada): 2 pontos bastam, e a chegada pode escorregar de lado
FICA_BAIXA_DIAM = 1.5  # chegada rapida: depois do quadro da queda, a bola nao sobe mais que isso (a areia espirra, a
                       # bola escorrega); uma defesa sobe muitos diametros
TAMANHO_FOLGA = 1.4    # no chao, a caixa tem o tamanho de uma bola de 21 cm naquele ponto (a distancia da camera
                       # ate ele), ate esse fator: o erro da caixa. bem maior e a bola no ar, mais perto da camera
FOLGA_BORRAO = 1.8     # bola rapida sem jogador perto: o borrao da exposicao infla a caixa (risca na direcao do
                       # movimento). com jogador perto fica a de cima (a defesa a 1 m do chao tambem infla a caixa)
CONFIRMA_S = 0.6       # na areia a bola que caiu fica; a defendida ja subiu antes disso
SEM_BOLA_S = 4.0       # rally sem bola vista por mais que isso acabou fora de vista
SEM_REDE_S = 6.0       # cada lado tem no maximo 3 toques: num rally vivo a bola passa a rede antes disso
BOLA_MORTA_S = 3.0     # depois do lance, o saque seguinte vem bem depois disso


def _iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Areia:
    def __init__(self, cal, zona, source_id):
        self.bola, self.cal, self.zona, self.source_id = Bola3D(cal), cal, zona, source_id
        self.rede_x = sum(p[0] for p in zona.poligono) / len(zona.poligono)
        ys = [p[1] for p in zona.poligono]
        Hi = np.linalg.inv(cal.H)                   # a linha da rede no chao, em pixel (pontas perto e longe)
        self.rede_px = [tuple((Hi @ [self.rede_x, y, 1.0])[:2] / (Hi @ [self.rede_x, y, 1.0])[2]) for y in (min(ys), max(ys))]
        self.em_jogo, self.queda, self.antes = False, None, None
        self.ultimo, self.morta_ate, self.agora, self.cruzou = -math.inf, -math.inf, -math.inf, -math.inf
        self.trilha = []                            # (t, u, v do centro, largura, track_id, v do pe, caixa de quem pode
                                                    # estar com ela na mao ou None, perto de jogador, jogador que a
                                                    # alcanca ou None) ~1 s
        self.descartada = -math.inf                 # a ultima queda descartada como defesa: nao se procura de novo
        self.toques, self._quebras, self._avaliado = [], [], -math.inf   # os toques do rally (toques.py)
        self.novos_toques = []                      # os achados desde a ultima leitura (o player mostra na hora)

    def quadro(self, t, candidatos, tids=None, jogadores=()):
        """candidatos como no Bola3D; tids, o track_id de cada um; jogadores, os da quadra (com bbox).
        devolve (estado da bola 3D, decisao ou None)"""
        self.agora = t
        e = self.bola.quadro(t, candidatos)
        if e is not None:
            X = e["X"]
            a = self.antes
            if (a is not None and t >= self.morta_ate
                    and (a[0] - self.rede_x) * (X[0] - self.rede_x) < 0 and min(a[2], X[2]) > REDE_Z):
                if not self.em_jogo:
                    self._abrir_rally()
                self.em_jogo, self.cruzou = True, t  # passou por cima da rede: saque ou ataque, bola em jogo
            self.antes = X
        # a trilha da imagem segue a bola sozinha, sem o 3D (o filtro recusa a bola logo que ela para, porque ainda
        # a preve caindo): a deteccao mais perto da ultima, ou a que o filtro usou para comecar
        self.trilha = [p for p in self.trilha if t - p[0] <= 1.0]
        ult, k = (self.trilha[-1] if self.trilha else None), None
        if ult is not None and candidatos:
            # onde a bola deve estar: a ultima posicao mais a velocidade dos dois ultimos pontos (a bola rapida salta
            # muito de um quadro para o outro); vale a mais perto dessa previsao ou da ultima posicao (a que parou)
            vu = vv = 0.0
            if len(self.trilha) >= 2 and ult[0] > self.trilha[-2][0]:
                a = self.trilha[-2]
                vu, vv = (ult[1] - a[1]) / (ult[0] - a[0]), (ult[2] - a[2]) / (ult[0] - a[0])
            dt = t - ult[0]
            alvos = ((ult[1], ult[2]), (ult[1] + vu * dt, ult[2] + vv * dt))
            dist = lambda c: min(math.hypot(c[0] - au, c[1] - av) for au, av in alvos)
            k = min(range(len(candidatos)), key=lambda i: dist(candidatos[i]))
            quadros = max(1.0, 30 * dt)             # o salto cresce com o buraco na deteccao
            if dist(candidatos[k]) > SALTO_DIAM * max(ult[3], candidatos[k][2]) * quadros:
                k = None
        if k is None and candidatos and (ult is None or t - ult[0] > 0.2):
            # sem trilha (ou a bola sumiu): recomeca na bola que o filtro usou, ou na mais provavel
            self.trilha = []
            k = e["usado"] if e is not None and e["visto"] else 0
        if k is not None:
            u, v, w = candidatos[k]
            if self._em_area(e if e is not None and e["visto"] else None, (u, v + w / 2)):
                self.ultimo = t                     # bola em jogo vista: so na area de jogo (a das placas nao conta)
            # na mao / perto de um jogador, com as caixas deste quadro: depois a caixa pode piscar
            self.trilha.append((t, u, v, w, tids[k] if tids else None, v + w / 2, *self._junto(u, v + w / 2, jogadores),
                                alcance(u, v, jogadores)))
            if self.queda is None:
                self.queda = self._achar_queda(jogadores)
            elif not self.queda["livre"] and self._defendida(t):
                self.descartada, self.queda = self.queda["t"], None   # subiu rapido ali logo depois: foi defesa
        self._achar_toques(t)
        decisao = None
        if self.queda is not None and t - self.queda["t"] >= CONFIRMA_S:
            decisao, self.queda = self._decidir(self.queda), None
        if self.em_jogo and t - self.ultimo > SEM_BOLA_S:
            self.em_jogo = False                    # o rally acabou fora de vista (ou so ha bola fora da area)
        if self.em_jogo and self.queda is None and t - self.cruzou > SEM_REDE_S:
            self.em_jogo = False                    # a bola nao passa a rede ha muito: o rally acabou sem queda vista
        return e, decisao

    @staticmethod
    def _vel(pts, minimo=3):
        """velocidade vertical do centro na imagem, pela reta ajustada aos pontos (o pixel de um quadro so treme),
        em diametros da bola por segundo (+ e descendo); None com menos de `minimo` pontos"""
        if len(pts) < minimo or pts[-1][0] - pts[0][0] <= 0:
            return None
        t, v = np.array([p[0] for p in pts]), np.array([p[2] for p in pts])
        return float(np.polyfit(t - t[0], v, 1)[0]) / float(np.median([p[3] for p in pts]))

    def _achar_queda(self, jogadores):
        """o primeiro quadro parado: a bola descia forte nos ANTES_S antes dele e nao desce nos DEPOIS_S a partir
        dele. o ponto e o pe nesse quadro: ja no chao (o quadro antes ainda pode ser a bola no ar, e o pe de uma bola
        no ar projeta alem no chao)"""
        tr = self.trilha
        for j in range(1, len(tr) - 1):
            q, fim = tr[j], tr[-1]
            if q[0] <= self.descartada:
                continue
            if fim[0] - q[0] < DEPOIS_S * 0.9:
                break
            queda = self._candidato(tr, j)
            if isinstance(queda, dict):
                return queda
        return None

    def _candidato(self, tr, j):
        """o ponto j da trilha e a queda? devolve a queda ou, se nao, o motivo (texto, para o diagnostico)"""
        q = tr[j]
        # a descida ate o proprio quadro da queda: 3 pontos; a devagar cobrindo 0,1 s (buraco no meio vale)
        antes = [p for p in tr[:j + 1] if q[0] - p[0] <= ANTES_S]
        desce = self._vel(antes)
        if desce is None:
            # cortada borrada: o detector ve a bola saindo da mao do atacante e depois so na areia. 2 pontos ate
            # ANTES_BORRAO_S e 0,1 s afastados dao a inclinacao firme; so vale se a descida for rapida
            antes = [p for p in tr[:j + 1] if q[0] - p[0] <= ANTES_BORRAO_S]
            desce = self._vel(antes, minimo=2) if q[0] - antes[0][0] >= 0.1 else None
            if desce is None or desce < DESCE_RAPIDA_DIAM_S:
                return f"descida: {len(antes)} ponto(s) em {q[0] - antes[0][0]:.2f} s" + (
                    f", {desce:.1f} diam/s (borrao so se rapida)" if desce is not None else "")
        rapida = desce >= DESCE_RAPIDA_DIAM_S
        if desce < DESCE_DIAM_S:
            return f"descida lenta {desce:.1f} diam/s"
        if q[0] - antes[0][0] < 0.1 and not rapida:
            return f"descida cobre so {q[0] - antes[0][0]:.2f} s e nao e rapida ({desce:.1f} diam/s)"
        janela = [p for p in tr[j:] if p[0] - q[0] <= DEPOIS_S + 0.05]
        if len(janela) < (2 if rapida else 3):
            return f"depois: so {len(janela)} ponto(s)"
        # na mao: a bola na coluna de um jogador em pe, acima dos pes. ponytail: a bola na areia logo atras dele cai
        # na mesma coluna e tambem conta (uma camera; o tamanho da caixa treme demais para separar, medido em 04/12)
        if any(p[6] is not None for p in tr if abs(p[0] - q[0]) <= MAO_S):
            return "na mao de jogador"              # (depois, a bola que escorrega na areia alem do pe dele tambem
                                                    # fica "acima do pe": so vale na queda)
        if np.median([p[2] for p in janela[1:]]) - q[2] > NIVEL_DIAM * q[3]:
            return "nivel: os seguintes ainda mais baixos (no ar)"
        if math.hypot(janela[1][1] - q[1], janela[1][2] - q[2]) > PASSO_CHAO_DIAM * q[3]:
            return "passo: saltou longe logo depois"
        if any((p[2] - q[2]) / q[3] > 1.0 for p in janela):
            return "continuou descendo (no ar)"
        # sem jogador perto (nem a rede), quem inverte a bola que descia e o chao: parar, rolar ou quicar, e
        # queda. com jogador perto, a subida pode ser defesa: so vale a bola que para (ou fica baixa)
        # no quique o quadro achado pode ser o ultimo no ar (os seguintes sobem): o toque e o mais baixo. o jogador
        # perto vale nos dois (com buraco na trilha, o toque pode ficar longe do quadro achado)
        baixo = max(tr[j:j + 3], key=lambda p: p[2])
        livre = (not any(p[7] for p in tr if min(abs(p[0] - q[0]), abs(p[0] - baixo[0])) <= PERTO_S)
                 and not self._na_rede(q[1], q[5], q[3]))
        if not livre and rapida:
            if any((q[2] - p[2]) / q[3] > FICA_BAIXA_DIAM for p in janela):
                return "jogador perto e a bola subiu (defesa)"
        elif not livre:
            parada = self._vel(janela)
            if parada is None or abs(parada) > PARADA_DIAM_S:
                return f"jogador perto e nao parou ({parada and round(parada, 1)} diam/s)"
            if (max(p[2] for p in janela) - min(p[2] for p in janela)) / q[3] > FAIXA_DIAM:
                return "jogador perto e saiu da faixa"
        if livre:
            q = baixo
        u, v = q[1], q[5]
        folga = FOLGA_BORRAO if livre and rapida else TAMANHO_FOLGA
        if not self._tamanho_de_chao((u, v), float(np.median([p[3] for p in janela])), folga):
            return "tamanho nao e de bola no chao (no ar)"
        return {"t": q[0], "px": (u, v), "w": q[3], "tid": q[4], "livre": livre}

    @staticmethod
    def _junto(u, pe, jogadores):
        """(caixa, perto) neste quadro, pelo pe da bola. caixa: a do jogador em pe em cuja coluna a bola esta, acima
        dos pes e ate meia altura acima da cabeca (bracos levantados no toque): pode estar na mao dele (o tamanho
        decide depois, na queda). perto: a caixa alargada, dos pes ate meia altura acima da cabeca"""
        mao, perto = None, False
        for jog in jogadores:
            b = jog.get("bbox")
            if not b:
                continue
            h, larg = b[3] - b[1], b[2] - b[0]
            if b[1] - 0.5 * h <= pe:
                if (h >= EM_PE * larg and b[0] - 0.15 * larg <= u <= b[2] + 0.15 * larg
                        and pe < b[3] - PES_FRACAO * h):
                    mao = b
                perto |= b[0] - 0.5 * larg <= u <= b[2] + 0.5 * larg and pe <= b[3] + 0.1 * h
        return mao, perto

    def _em_area(self, e, pe):
        """a bola esta na area de jogo (quadra mais a zona livre)? pelo 3D, ou pelo pe na areia se o 3D nao a usou"""
        x, y = (float(e["X"][0]), float(e["X"][1])) if e is not None else para_metros(self.cal, pe)
        xs, ys = [p[0] for p in self.zona.poligono], [p[1] for p in self.zona.poligono]
        return (min(xs) - ZONA_LIVRE_M <= x <= max(xs) + ZONA_LIVRE_M
                and min(ys) - ZONA_LIVRE_M <= y <= max(ys) + ZONA_LIVRE_M)

    def _na_rede(self, u, pe, w):
        """o pe da bola perto da linha da rede na imagem (a camera esta quase no plano da rede: a rede, em qualquer
        altura, cai perto da linha que ela faz no chao)"""
        (u0, v0), (u1, v1) = self.rede_px
        u_rede = u0 + (u1 - u0) * (pe - v0) / (v1 - v0) if v1 != v0 else u0
        return abs(u - u_rede) < REDE_DIAM * w

    def _tamanho_de_chao(self, pe, w, folga=TAMANHO_FOLGA):
        """a caixa de largura w tem o tamanho de uma bola parada no chao no ponto do pe (pela homografia)?"""
        x, y = para_metros(self.cal, pe)
        dist = float(np.linalg.norm(np.array([x, y, D_BOLA / 2]) - self.bola.cam.centro))
        razao = w / (self.bola.f * D_BOLA / dist)
        return 1 / folga <= razao <= folga

    def _abrir_rally(self):
        """rally novo: zera os toques. o saque e o comeco do voo que cruzou a rede, se quem a tinha estava atras da
        linha de fundo"""
        self.toques, self._quebras, self._avaliado = [], [], self.agora
        voo = []
        for p in reversed(self.trilha):             # o voo atual, de tras para frente, sem buraco grande
            if voo and voo[-1][0] - p[0] > 0.15:
                break
            voo.append(p)
        for p in reversed(voo):                     # o primeiro ponto do voo com alguem ao alcance
            if p[8] is not None:
                self._registrar(p, 0.0)
                if self.toques[-1]["tipo"] != "saque":
                    self.toques.pop()               # comeco de clipe no meio do rally: nao se sabe quem sacou
                break

    def _achar_toques(self, t):
        """avalia as quebras do voo com 0,2 s de folga (a velocidade depois) e fica a mais forte de cada grupo de 0,15 s
        com um jogador ao alcance: um toque"""
        tr = self.trilha
        for j, p in enumerate(tr):
            if p[0] > self._avaliado and t - p[0] >= TOQUE_JANELA_S:
                self._avaliado = p[0]
                r = quebra(tr, j, D_BOLA)
                if r is not None and r[0] >= QUEBRA_DIAM_S:
                    self._quebras.append((p, *r))
        while self._quebras and t - self._quebras[0][0][0] >= TOQUE_JANELA_S + NMS_S:
            grupo = [self._quebras.pop(0)]
            while self._quebras and self._quebras[0][0][0] - grupo[-1][0][0] <= NMS_S:
                grupo.append(self._quebras.pop(0))
            p, _, vel = max(grupo, key=lambda x: x[1])
            if self.em_jogo and p[8] is not None and p[0] > self.morta_ate:
                self._registrar(p, vel)

    def _registrar(self, p, vel_depois):
        j = p[8]
        toque = {"t": p[0], "numero": j.get("numero"), "metade": j.get("metade"), "track_id": j.get("track_id"),
                 "m": j.get("m") or [None, None], "altura": altura_no_corpo(p[2], j["bbox"]), "vel_depois": vel_depois,
                 "px": (p[1], p[2])}
        xs = [c[0] for c in self.zona.poligono]
        toque["tipo"] = tipo(toque, self.toques, max(xs) - min(xs))
        self.toques.append(toque)
        self.novos_toques.append(toque)

    def tirar_toques(self):
        """os toques achados desde a ultima chamada (e os esquece)"""
        novos, self.novos_toques = self.novos_toques, []
        return novos

    def fechar_rally(self):
        """o arbitro marcou o ponto: o rally acabou (a queda ninguem viu), e o que cai depois e bola morta"""
        self.em_jogo, self.queda, self.morta_ate = False, None, self.agora + BOLA_MORTA_S

    def _defendida(self, t):
        """a bola subindo rapido perto da queda, na imagem, logo depois dela: a reta dos ultimos DEPOIS_S sobe"""
        q = self.queda
        ultimos = [p for p in self.trilha if p[0] > q["t"] and t - p[0] <= DEPOIS_S]
        sobe = self._vel(ultimos)
        return (sobe is not None and -sobe > DESCE_DIAM_S
                and math.hypot(ultimos[-1][1] - q["px"][0], ultimos[-1][5] - q["px"][1]) <= PERTO_DIAM * q["w"])

    def _decidir(self, q):
        if not self.em_jogo or q["t"] < self.morta_ate:
            return None                             # bola morta: fora do rally nada e lance
        cal, zona = self.cal, self.zona
        pe = np.array(q["px"])
        ponto = para_metros(cal, pe)
        if distancia_cm(ponto, zona.poligono) > 100 * ZONA_LIVRE_M:
            return None                             # alem da zona livre: nao e lance nem fecha o rally
        self.em_jogo, self.morta_ate = False, q["t"] + BOLA_MORTA_S
        # incerteza do ponto: o pe da caixa (SIGMA_PX) levado ao chao
        sigma_m = np.hypot(*(np.array(para_metros(cal, pe + SIGMA_PX)) - np.array(ponto)))
        sigma_cm = banda_de_duvida_cm(cal.rms_cm, 100 * sigma_m, zona.erro_cm)
        d = arbitrar((float(ponto[0]), float(ponto[1])), sigma_cm, self.source_id, cal.versao, q["tid"], _iso(q["t"]), zona)
        toques = [x for x in self.toques if x["t"] <= q["t"] + 0.05]
        resumo = [{"numero": x["numero"], "metade": x["metade"], "tipo": x["tipo"], "track_id": x["track_id"],
                   "antes_s": round(q["t"] - x["t"], 2)} for x in toques]
        return d | {"metodo": "queda_vista", "point_px": [round(float(pe[0]), 1), round(float(pe[1]), 1)],
                    "altura_contato_m": 0.0, "toques": resumo, "ultimo_toque": resumo[-1] if resumo else None}
