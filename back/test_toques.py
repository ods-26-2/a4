"""toques do rally na areia: quem tocou, o tipo do toque e o ultimo toque, que decide o ponto da bola fora"""
import os
import tempfile

import numpy as np

import cena_sintetica as cena
from arbitragem import calibracao, medida_oficial
from praia import D_BOLA, Areia

os.environ.setdefault("A4_DADOS_DIR", tempfile.mkdtemp())
os.environ.setdefault("A4_MODO_DEMO", "false")
from main import ganhador  # noqa: E402

cal = calibracao(cena.envelope())
rng = np.random.default_rng(0)
R = D_BOLA / 2


def caixa(X, ruido_px=1.5, ruido_tam=0.15):
    u, v = cena.pixel(X) + rng.normal(0, ruido_px, 2)
    w = cena.K[0, 0] * D_BOLA / np.linalg.norm(X - cena.CENTRO) * (1 + rng.normal(0, ruido_tam))
    return float(u), float(v), float(w)


def jogador(numero, metade, x, y, altura=1.9, meia=0.35):
    pe, cabeca = cena.pixel(np.array([x, y, 0.0])), cena.pixel(np.array([x, y, altura]))
    lado = abs(cena.pixel(np.array([x + meia, y, altura / 2]))[0] - cena.pixel(np.array([x, y, altura / 2]))[0])
    return {"numero": numero, "metade": metade, "track_id": f"t-person-{numero}", "px": [float(pe[0]), float(pe[1])],
            "m": [x, y], "bbox": [float(pe[0] - lado), float(cabeca[1]), float(pe[0] + lado), float(pe[1])]}


def rally(inicio, v0, toques):
    """a bola sai de `inicio` com v0 no t=0; cada toque (t, v_saida) a manda de onde ela estiver com v_saida; depois do
    ultimo, voa ate a areia e para. devolve (pontos, onde cada toque aconteceu, onde caiu)"""
    pts, p, v, t0, contatos = [], np.array(inicio, float), np.array(v0, float), 0.0, []
    for t1, v1 in toques + [(None, None)]:
        n = round(t0 * 30)
        while True:
            t = n / 30
            X = cena._voo(p, v, t - t0)
            if t1 is not None and t >= t1 - 1e-9:
                p, v, t0 = cena._voo(p, v, t1 - t0), np.array(v1, float), t1
                contatos.append(p)
                break
            if t1 is None and X[2] <= R:
                X = np.array([X[0], X[1], R])
                pts += [(t + k / 30, X) for k in range(45)]       # parada 1,5 s
                return pts, contatos, X
            pts.append((t, X))
            n += 1


def jogar(pts, jogadores):
    a = Areia(cal, medida_oficial("areia"), "cam0")
    return [d for t, X in pts if (d := a.quadro(t, [caixa(X)], jogadores=jogadores(t))[1])]


# 1. saque do P1 (atras do fundo A), recepcao do P3, levantamento do P4 e ataque do P3, que cai dentro na metade A
saque = ((-1.0, 4.0, 2.8), (13.0, 0.0, 3.0))
pts, c, chao = rally(*saque, [(1.0, (-1.0, 0.5, 6.5)), (2.1, (-2.0, -0.3, 4.5)), (2.85, (-16.0, 0.5, -5.0))])
recepcao, levanta, ataque = c
p1 = jogador(1, "A", -1.0, 4.3)
p2 = jogador(2, "A", 5.0, 7.0)
p3_rec, p3_ata = jogador(3, "B", recepcao[0], recepcao[1] + 0.3), jogador(3, "B", ataque[0], ataque[1] + 0.3)
p4 = jogador(4, "B", levanta[0], levanta[1] + 0.3)
em_quadra = lambda t: [p1, p2, p3_rec if t < 2.4 else p3_ata, p4]
d = jogar(pts, em_quadra)
assert len(d) == 1 and d[0]["veredito"] == "dentro" and d[0]["lado"] == "A", d
seq = [(x["numero"], x["tipo"]) for x in d[0]["toques"]]
assert seq == [(1, "saque"), (3, "recepcao"), (4, "levantamento"), (3, "ataque")], seq
assert d[0]["ultimo_toque"]["numero"] == 3 and d[0]["ultimo_toque"]["metade"] == "B", d[0]["ultimo_toque"]
assert ganhador(d[0] | {"anulada": False}) == "B", "dentro na metade A: ponto de B"
print("rally saque-recepcao-levantamento-ataque ok")

# 2. a recepcao do P3 espirra para fora atras do fundo B: bola fora na metade B, mas quem tocou por ultimo foi B.
# ponto de A (a regra antiga, sem toques, dava a B)
pts, c, chao = rally(*saque, [(1.0, (9.0, 0.5, 4.0))])
assert chao[0] > 16.3, chao                              # passa do fundo B
p3 = jogador(3, "B", c[0][0], c[0][1] + 0.3)
d = jogar(pts, lambda t: [p1, p2, p3, p4])
assert len(d) == 1 and d[0]["veredito"] == "fora" and d[0]["lado"] == "B", d
assert [(x["numero"], x["tipo"]) for x in d[0]["toques"]] == [(1, "saque"), (3, "recepcao")], d[0]["toques"]
assert ganhador(d[0] | {"anulada": False}) == "A", "fora depois do toque de B: ponto de A"
assert ganhador({"anulada": False, "veredito": "fora", "lado": "B"}) == "B", "sem toques vistos, a regra de antes"
print("bola fora decidida pelo ultimo toque ok")
