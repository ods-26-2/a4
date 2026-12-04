"""os toques do rally (areia): quem tocou a bola, de que lado e o tipo do toque

um toque e uma quebra no voo: a velocidade da bola na imagem antes e depois do ponto muda mais do que a gravidade
explica, com um jogador ao alcance (a bola que passa por cima de alguem, ou no alto da propria parabola, nao quebra).
a sequencia dos toques da a posse (ate 3 por lado) e o ultimo toque, que decide o ponto da bola fora: perde quem tocou
por ultimo. a mesma ideia do PLAYER_CONTACTS.md do fast-volleyball-tracking-inference (MIT)"""
import math

import numpy as np

G = 9.81
JANELA_S = 0.2         # a velocidade antes e a depois do ponto, cada uma numa reta de ate 0,2 s
QUEBRA_DIAM_S = 20.0   # o que sobra da mudanca de velocidade, tirada a gravidade (~4 m/s): alguem bateu na bola
NMS_S = 0.3            # dois toques nunca a menos que isso: fica a quebra mais forte (cada toque quebra as
                       # retas numa faixa de +-JANELA_S em volta dele)
CABECA = 0.15          # bola acima disso na altura do jogador (0 = topo da caixa, 1 = pes): por cima da cabeca
REDE_M = 1.5           # junto a rede (bloqueio)
RAPIDA_DIAM_S = 40.0   # bola saindo mais rapido que isso (~8 m/s): ataque
FUNDO_M = 0.5          # o sacador fica atras da linha de fundo (ou em cima dela)


def alcance(u, v, jogadores):
    """o jogador que alcanca a bola (centro u, v) neste quadro: a caixa alargada para os bracos (acima da cabeca, para
    os lados, mergulho). com mais de um, o mais perto em unidades da propria caixa (a caixa grande, perto da camera,
    nao engole o toque do jogador pequeno, longe). None se ninguem"""
    melhor, menor = None, math.inf
    for j in jogadores:
        b = j.get("bbox")
        if not b:
            continue
        h, w = b[3] - b[1], b[2] - b[0]
        if b[0] - 0.6 * w <= u <= b[2] + 0.6 * w and b[1] - 0.6 * h <= v <= b[3] + 0.1 * h:
            dist = math.hypot((u - (b[0] + b[2]) / 2) / w, (v - (b[1] + b[3]) / 2) / h)
            if dist < menor:
                melhor, menor = j, dist
    return melhor


def _inclinacao(pts, i):
    t = np.array([p[0] for p in pts])
    return float(np.polyfit(t - t.mean(), np.array([p[i] for p in pts]), 1)[0]), float(t.mean())


def quebra(tr, j, diametro_m):
    """quanto o voo quebra no ponto j da trilha (t, u, v, largura, ...): a mudanca de velocidade na imagem, tirada a
    gravidade, em diametros/s; mais a velocidade depois, em diametros/s. None sem 3 pontos de cada lado"""
    q = tr[j]
    antes = [p for p in tr[:j + 1] if q[0] - p[0] <= JANELA_S]
    depois = [p for p in tr[j:] if p[0] - q[0] <= JANELA_S]
    if len(antes) < 3 or len(depois) < 3:
        return None
    w = float(np.median([p[3] for p in antes + depois]))
    (vu_a, ta), (vv_a, _) = _inclinacao(antes, 1), _inclinacao(antes, 2)
    (vu_d, td), (vv_d, _) = _inclinacao(depois, 1), _inclinacao(depois, 2)
    gravidade = G * (td - ta) * w / diametro_m     # px/s que a gravidade soma para baixo entre as duas retas
    return math.hypot(vu_d - vu_a, vv_d - vv_a - gravidade) / w, math.hypot(vu_d, vv_d) / w


def altura_no_corpo(v, bbox):
    """a bola (centro v na imagem) na altura do jogador: 0 no topo da caixa, 1 nos pes, negativo acima da cabeca"""
    return (v - bbox[1]) / max(bbox[3] - bbox[1], 1.0)


def tipo(toque, anteriores, comprimento_m=16.0):
    """o tipo do toque pelo lugar do jogador, a altura da bola no corpo dele e o que veio antes no rally:
    saque, recepcao, defesa, levantamento, ataque ou bloqueio"""
    x = toque["m"][0]                               # None: jogador sem posicao no chao (nao e saque nem bloqueio)
    if not anteriores:
        return "saque" if x is not None and (x < FUNDO_M or x > comprimento_m - FUNDO_M) else "defesa"
    ant = anteriores[-1]
    posse = 1                                       # o toque na posse do time: 1, 2, 3 (a praia conta o bloqueio)
    for a in reversed(anteriores):
        if a["metade"] != toque["metade"]:
            break
        posse += 1
    por_cima = toque["altura"] < CABECA
    if (por_cima and x is not None and abs(x - comprimento_m / 2) < REDE_M and ant["metade"] != toque["metade"]
            and ant["tipo"] == "ataque"):
        return "bloqueio"
    if posse >= 3 or (por_cima and toque["vel_depois"] >= RAPIDA_DIAM_S):
        return "ataque"
    if posse == 2:
        return "levantamento"
    if ant["tipo"] == "saque" and ant["metade"] != toque["metade"]:
        return "recepcao"
    return "defesa"
