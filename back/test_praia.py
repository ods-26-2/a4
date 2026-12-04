"""python test_praia.py -- a bola 3D por quadro na areia: pixel + tamanho da bola + gravidade"""
import numpy as np

import cena_sintetica as cena
from arbitragem import calibracao
from praia import D_BOLA, Bola3D

cal = calibracao(cena.envelope())
rng = np.random.default_rng(0)


def caixa(X, ruido_px=1.5, ruido_tam=0.15):
    """a bola de centro X vista pela camera da cena: (u, v, largura), com o ruido de um detector"""
    u, v = cena.pixel(X) + rng.normal(0, ruido_px, 2)
    w = cena.K[0, 0] * D_BOLA / np.linalg.norm(X - cena.CENTRO) * (1 + rng.normal(0, ruido_tam))
    return (float(u), float(v), float(w))


def rodar(pontos, com=lambda t, X: [caixa(X)]):
    """[(t, X)] pelo filtro; devolve [(t, X verdadeiro, estado)]"""
    b = Bola3D(cal)
    return [(t, X, b.quadro(t, com(t, X))) for t, X in pontos]


def erro(e, X):
    return float(np.linalg.norm(np.array(e["X"]) - X))


# 1. levantamento de 1,2 s no meio da quadra: so pixel e tamanho (15% de erro) dao a posicao 3D. com uma
# camera a ~19 m, o tamanho sozinho deixa ~0,6 m de profundidade em 20 quadros; a gravidade ajuda o quanto
# SIGMA_ACEL deixa (24 voos na cena: mediana 0,57 m, p90 1,1 m)
voo = [(n / 30, cena._voo((5.0, 3.0, 1.0), (4.0, 1.5, 7.0), n / 30)) for n in range(36)]
saida = rodar(voo)
erros = [erro(e, X) for _, X, e in saida]
assert np.mean(erros[-10:]) < 0.8 and max(erros[15:]) < 1.5, [round(x, 2) for x in erros]
print("voo 3D pelo tamanho e pela gravidade ok")

# 2. buraco de 0,33 s sem deteccao (jogador na frente): o filtro atravessa pela gravidade
saida = rodar(voo, lambda t, X: [] if 0.4 <= t < 0.73 else [caixa(X)])
assert all(e is not None for _, _, e in saida), "perdeu a bola no buraco"
assert max(erro(e, X) for t, X, e in saida if 0.4 <= t < 0.73) < 1.5
assert np.mean([erro(e, X) for _, X, e in saida[-8:]]) < 0.6
print("buraco na deteccao ok")

# 3. a bola parada na mao do gandula aparece junto: a do voo segue sendo a seguida
gandula = np.array([17.5, -2.5, 1.2])
saida = rodar(voo, lambda t, X: [caixa(gandula, 0.5, 0.05), caixa(X)] if t > 0.2 else [caixa(X)])
assert np.mean([erro(e, X) for _, X, e in saida[-10:]]) < 0.6
print("bola do gandula ignorada ok")

# 4. a bola cai na areia e para: o filtro fica com ela no chao, e o chao da o ponto da homografia
chao = np.array([10.0, 5.0])
v = np.array([3.0, 0.5, -6.0])
descida = [(1.0 + n / 30, cena._voo((*chao, D_BOLA / 2), v, n / 30)) for n in range(-18, 1)]
parada = [(1.0 + n / 30, np.array([*chao, D_BOLA / 2])) for n in range(1, 16)]
saida = rodar(descida + parada)
fim = saida[-1][2]
assert fim["no_chao"] and np.hypot(*(np.array(fim["X"][:2]) - chao)) < 0.3 and abs(fim["X"][2]) < 0.2, fim
print("bola parada na areia ok")

# 5. no back: a bola dentro da caixa de quem nao joga (gandula) e o ponto que o I2 so previu ficam de fora
import os, tempfile  # noqa: E402
os.environ.setdefault("A4_DADOS_DIR", tempfile.mkdtemp())
from main import candidatas_3d  # noqa: E402
i2 = {"jogo": {"bbox": [100, 100, 120, 118], "predicted": False, "confidence": 0.4},
      "gandula": {"bbox": [500, 300, 516, 316], "predicted": False, "confidence": 0.9},
      "prevista": {"bbox": [200, 200, 220, 220], "predicted": True, "confidence": 0.8}}
pontos = [("gandula", (508, 316)), ("prevista", (210, 220)), ("jogo", (110, 118))]
assert candidatas_3d(pontos, i2, [[480, 250, 540, 420]]) == [("jogo", (110.0, 109.0, 18))], candidatas_3d(pontos, i2, [[480, 250, 540, 420]])
print("candidatas da bola 3D ok")

# rally na areia: o lance sai da QUEDA VISTA NA IMAGEM. o saque (bola passando por cima da rede) poe a bola em
# jogo; a queda e a bola que desce na imagem e para de descer (parada ou rolando), fora da mao de um jogador; o
# ponto e o pe dela nesse quadro pela homografia. queda que ninguem viu nao vira lance: o arbitro marca o ponto.
# a bola 3D (o filtro) so diz se ela passou por cima da rede e mostra a bola no campinho
from arbitragem import medida_oficial  # noqa: E402
from praia import Areia  # noqa: E402

R = D_BOLA / 2


def ate_o_chao(X0, v0, t0=0.0):
    """o voo de X0 com v0 ate a bola encostar na areia: [(t, X)]"""
    pts = []
    for n in range(0, 300):
        X = cena._voo(X0, v0, n / 30)
        if X[2] < R:
            break
        pts.append((t0 + n / 30, X))
    return pts


def parada(X, t0, s):
    return [(t0 + n / 30, np.array([X[0], X[1], R])) for n in range(1, int(s * 30))]


def jogar(pontos, visivel=lambda t, X: True, jogadores=lambda t: [], caixas=None):
    a = Areia(cal, medida_oficial("areia"), "cam0")
    caixas = caixas or (lambda t, X: [caixa(X)])
    return [d for t, X in pontos if (d := a.quadro(t, caixas(t, X) if visivel(t, X) else [], jogadores=jogadores(t))[1])]


def perto(d, alvo, tol):
    return len(d) == 1 and np.hypot(*(np.array(d[0]["position_m"]) - alvo[:2])) < tol


saque = ate_o_chao((-1.0, 4.0, 2.8), (12.0, 0.0, 4.0))
pouso, fim = saque[-1][1], saque[-1][0]
chao_px = cena.pixel(np.array([*pouso[:2], 0.0]))

# 5. saque e queda vista: um lance, no ponto da queda, com o vermelho no pe da bola
d = jogar(saque + parada(pouso, fim, 1.5))
assert perto(d, pouso, 0.3) and d[0]["veredito"] == "dentro" and d[0]["lado"] == "B", d
assert np.hypot(*(np.array(d[0]["point_px"]) - chao_px)) < 15, (d[0]["point_px"], chao_px)
print("saque e queda vista na areia ok")

def corpo_em(x, y, altura=1.9, meia_largura=0.35):
    """a caixa (bbox) de um jogador em pe no ponto (x, y) da areia"""
    pe, cabeca = cena.pixel(np.array([x, y, 0.0])), cena.pixel(np.array([x, y, altura]))
    lado = cena.pixel(np.array([x + meia_largura, y, altura / 2]))[0] - cena.pixel(np.array([x, y, altura / 2]))[0]
    return [pe[0] - abs(lado), cabeca[1], pe[0] + abs(lado), pe[1]]


# 6. defesa rente: a bola chega a 40 cm do chao e sobe rapido, no defensor que esta ali. nao e chao
defesa = cena.toque((12.0, 4.0, 0.4), (4.0, 0.0, -6.0), (-2.0, 0.5, 7.0), antes_s=0.5, depois_s=0.8, t_toque=fim - 0.2)
defensor = corpo_em(12.3, 4.0)
assert jogar([p for p in saque if p[0] < fim - 0.7] + defesa, jogadores=lambda t: [{"bbox": defensor}]) == []
print("defesa rente nao e chao ok")

# 7. bola morta: sem saque, a bola cai da mao e fica na areia (gandula, sacador). nao e lance
caida = ate_o_chao((3.0, 2.0, 1.2), (0.5, 0.0, 0.0))
assert jogar(caida + parada(caida[-1][1], caida[-1][0], 1.5)) == []
print("bola morta sem saque ok")

# 8. em jogo, a bola some antes do chao (jogador na frente, placar da transmissao, borda): ninguem viu a queda,
# nao vira lance (o arbitro marca o ponto)
assert jogar(saque + parada(pouso, fim, 1.5), visivel=lambda t, X: not (t > fim - 0.25)) == []
print("queda escondida nao vira lance ok")

# 9. a bola cai, rola 2 m de lado e para: o lance e onde ela tocou, nao onde parou
rola = [(fim + n / 30, np.array([pouso[0] + 2.0 * n / 15, pouso[1], R])) for n in range(1, 16)]
assert perto(jogar(saque + rola + parada(rola[-1][1], rola[-1][0], 1.5)), pouso, 0.5)
print("lance onde tocou, nao onde parou ok")

# 10. o 3D erra a profundidade no fim do voo (caixa 30% menor): a queda vista na imagem nao depende dele
d = jogar(saque + parada(pouso, fim, 1.5), caixas=lambda t, X: [(lambda u, v, w: (u, v, w * 0.7 if 0.9 < t <= fim else w))(*caixa(X))])
assert perto(d, pouso, 0.3), (d, pouso)
print("queda vista mesmo com o 3D errado ok")

# 11. a bola para de descer na mao de um jogador (manchete segurada, bola pega): nao e chao. o jogador esta em pe
# sob a bola: a bola fica dentro da caixa dele, acima dos pes
mao = np.array([12.0, 4.0, 1.0])
pega = [p for p in saque if p[1][2] > 1.0] + [(saque[-1][0] + n / 30, mao) for n in range(1, 40)]
u, v = cena.pixel(mao)
corpo = [[u - 25, v - 40, u + 25, cena.pixel(np.array([12.0, 4.0, 0.0]))[1]]]
assert jogar(pega, jogadores=lambda t: [{"bbox": corpo[0]}]) == []
print("bola parada na mao nao e chao ok")

# 12. queda falsa do vídeo (4,7 s e 31,8 s): a bola desce e segue de lado, rapido, na mesma altura da imagem. na
# vertical ela "parou", mas a caixa e bem maior que a de uma bola no chao naquele pixel: esta no ar, mais perto da
# camera. so e chao com o tamanho de uma bola no chao ali (folga do erro da caixa)
a = Areia(cal, medida_oficial("areia"), "cam0")
chao = np.array([10.0, 5.0, R])
u, v = cena.pixel(chao)
w = cena.K[0, 0] * D_BOLA / np.linalg.norm(chao - cena.CENTRO)
assert a._tamanho_de_chao((u, v + w / 2), w * 1.2) and not a._tamanho_de_chao((u, v + w / 2), w * 1.8), w
print("queda so com o tamanho de bola no chao ok")

# 13. o + Ponto do arbitro fecha o rally: a bola morta que cai depois (jogada para o sacador) nao vira lance
a = Areia(cal, medida_oficial("areia"), "cam0")
for t, X in saque[:30]:
    a.quadro(t, [caixa(X)])
assert a.em_jogo, "o saque passou por cima da rede"
a.fechar_rally()
caida = ate_o_chao((3.0, 2.0, 1.2), (0.5, 0.0, 0.0), t0=saque[29][0] + 1.0)
assert [d for t, X in caida + parada(caida[-1][1], caida[-1][0], 1.5) if (d := a.quadro(t, [caixa(X)])[1])] == []
print("ponto do arbitro fecha o rally ok")

# 14. cortada rapida (~30 m/s): o saque passa a rede (abre o rally), some 1 s (recepcao e levantamento) e vem a
# cortada: poucos quadros na descida, o detector perde 2 dos ultimos 4 (borrao), a bola bate na areia e escorrega
# de lado. e chao
corte = [p for p in saque if p[0] <= 1.0]
ataque = ate_o_chao((7.0, 2.0, 3.2), (22.0, 1.5, -18.0), t0=corte[-1][0] + 1.0)
bate = ataque[-1][1]
perdidos = {ataque[-2][0], ataque[-4][0]}
escorrega = [(ataque[-1][0] + n / 30, np.array([bate[0] + 0.15 * n, bate[1], R])) for n in range(1, 8)]
d = jogar(corte + ataque + escorrega + parada(escorrega[-1][1], escorrega[-1][0], 1.0),
          visivel=lambda t, X: t not in perdidos)
assert perto(d, bate, 0.5), (d, bate)
print("cortada rapida que bate na areia ok")

# 15. quique: a bola desce, bate na areia longe de qualquer jogador e sobe de novo. sem jogador para tocar, so o
# chao inverte a bola: e queda, no ponto do quique
bate = np.array([12.0, 4.0, R])
abre = [p for p in saque if p[0] <= 1.0]           # o saque passa a rede (abre o rally) e some
quique = cena.toque(bate, (4.0, 0.0, -7.0), (3.0, 0.0, 3.5), antes_s=0.6, depois_s=0.6, t_toque=2.6)
d = jogar(abre + quique, jogadores=lambda t: [{"bbox": corpo_em(5.0, 4.0)}])
assert perto(d, bate, 0.3), (d, bate)
print("quique longe de jogador e chao ok")

# 16. a bola cai e rola para longe da camera (sobe na imagem devagar): e queda, no ponto onde bateu
cai = ate_o_chao((9.0, 3.0, 3.0), (6.0, 0.5, 0.0), t0=2.0)
toca = cai[-1][1]
rola_longe = [(cai[-1][0] + n / 30, np.array([toca[0], toca[1] + 2.5 * n / 30, R])) for n in range(1, 25)]
d = jogar(abre + cai + rola_longe + parada(rola_longe[-1][1], rola_longe[-1][0], 1.0))
assert perto(d, toca, 0.4), (d, toca)
print("queda que rola para longe da camera ok")

# 17. zona livre: a regra da praia poe 3 m de area de jogo em volta da quadra. a bola que para alem disso (nas
# placas, onde ficam gandula e bola reserva) nao vira lance nem fecha o rally: a queda de verdade depois ainda vale
longe = ate_o_chao((9.0, 10.0, 3.0), (2.0, 2.5, 0.0), t0=2.0)     # para a ~4 m atras do fundo longe
assert longe[-1][1][1] > 8 + 3.5, longe[-1][1]
depois = ate_o_chao((9.0, 3.0, 3.0), (6.0, 0.5, 0.0), t0=longe[-1][0] + 1.0)
d = jogar(abre + longe + parada(longe[-1][1], longe[-1][0], 0.8) + depois + parada(depois[-1][1], depois[-1][0], 1.0))
assert perto(d, depois[-1][1], 0.4), d
print("bola alem da zona livre nao e lance ok")

# 18. mergulho: o jogador deitado na areia (caixa larga e baixa) e a bola cai ao lado do braco dele. nao esta na
# mao (so quem esta em pe segura a bola acima dos pes): e queda
cai2 = ate_o_chao((9.0, 3.0, 3.0), (6.0, 0.5, 0.0), t0=2.0)
p2 = cena.pixel(cai2[-1][1])
deitado = [p2[0] - 70, p2[1] - 30, p2[0] + 15, p2[1] + 20]
d = jogar(abre + cai2 + parada(cai2[-1][1], cai2[-1][0], 1.0), jogadores=lambda t: [{"bbox": deitado}])
assert perto(d, cai2[-1][1], 0.4), d
print("queda ao lado do jogador mergulhado ok")

# 19. a queda do rally ninguem viu; depois so aparece bola parada nas placas (fora da area de jogo: gandula, bola
# reserva). ela nao segura o rally aberto: 4 s sem bola em jogo e o rally acabou, e a bola jogada ao sacador depois
# (cai e para na quadra, sem passar a rede) nao vira lance
escondida = [p for p in saque if p[0] <= fim - 0.3]
placas = [(fim + 0.5 + n / 30, np.array([4.0, 12.5, 0.6])) for n in range(0, 150)]      # 5 s na mao do gandula
joga = ate_o_chao((2.0, 3.0, 2.5), (-1.0, 1.0, 1.0), t0=placas[-1][0] + 0.5)
d = jogar(escondida + placas + joga + parada(joga[-1][1], joga[-1][0], 1.0))
assert d == [], d
print("bola nas placas nao segura o rally ok")

# 20. cada lado tem no maximo 3 toques: num rally vivo a bola passa a rede a cada poucos segundos. a queda ninguem
# viu e a bola fica na quadra, na mao de um jogador andando (pedido de tempo, bola parada): 6 s sem passar a rede e o
# rally acabou; a bola que ele solta depois nao vira lance
andando = [(fim - 0.2 + n / 30, np.array([10.0 + n / 150, 4.0, 1.0])) for n in range(0, 240)]   # 8 s, a 1 m do chao
solta = ate_o_chao(andando[-1][1], (0.0, 0.0, 0.0), t0=andando[-1][0] + 1 / 30)
dono = lambda t: [{"bbox": corpo_em(10.0 + max(0.0, min(t - andando[0][0], 8.0)) / 5 + 0.3, 4.0)}]  # quem segura
d = jogar(escondida + andando + solta + parada(solta[-1][1], solta[-1][0], 1.0), jogadores=dono)
assert d == [], d
print("rally sem passar a rede acaba ok")

# 21. cortada borrada: o detector ve a bola saindo da mao do atacante e depois so ela ja na areia (os quadros da
# descida, ~0,25 s, sao borrao). a descida rapida sai desses 2 pontos afastados: e queda, no ponto da areia
ataque2 = ate_o_chao((7.0, 2.0, 3.2), (22.0, 1.5, -18.0), t0=abre[-1][0] + 1.0)
bate2 = ataque2[-1][1]
borrao = {t for t, X in ataque2[1:-1]}                          # so a mao do atacante e o chao aparecem
quica2 = cena.toque(bate2, (22.0, 1.5, -12.0), (12.0, 1.0, 3.0), antes_s=0.0, depois_s=0.5, t_toque=ataque2[-1][0])[1:]
some = [(quica2[-1][0] + n / 30, quica2[-1][1]) for n in range(1, 30)]       # depois a bola sai de vista
d = jogar(abre + ataque2 + quica2 + some, visivel=lambda t, X: t not in borrao and t <= quica2[-1][0])
assert perto(d, bate2, 0.5), (d, bate2)
print("cortada com a descida borrada ok")

# 22. o borrao da cortada infla a caixa na chegada (a bola rapida risca a imagem durante a exposicao): a caixa da bola
# na areia sai ~60% maior que a de uma bola parada ali. sem jogador perto, a bola rapida que para de descer bateu no
# chao: e queda mesmo com a caixa inflada
inflada = lambda t, X: [(lambda u, v, w: (u, v, w * 1.6 if -0.1 <= t - ataque2[-1][0] <= 0.25 else w))(*caixa(X))]
d = jogar(abre + ataque2 + quica2 + some, visivel=lambda t, X: t not in borrao and t <= quica2[-1][0], caixas=inflada)
assert perto(d, bate2, 0.5), (d, bate2)
print("cortada com a caixa inflada pelo borrao ok")

