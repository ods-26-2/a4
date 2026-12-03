"""python test_arbitragem.py -- regra de dentro e fora e o quique pela trajetoria 3D"""
import numpy as np

import cena_sintetica as cena
from arbitragem import Detector, arbitrar, calibracao
from trajetoria import Arco, Camera, sem_distorcao


def decide(x, y, sigma_cm=5.0):
    return arbitrar((x, y), sigma_cm, "cam0", "cal-cam0-3", "t-0001", "2026-10-16T12:00:00.000Z")


d = decide(17.0, 4.5)
assert (d["veredito"], d["lado"]) == ("dentro", "B"), d
assert (d["artifact_version"], d["track_id"]) == ("cal-cam0-3", "t-0001"), d
d = decide(18.5, 4.5)
assert (d["veredito"], d["distancia_cm"]) == ("fora", 50.0), d
assert decide(18.02, 4.5)["veredito"] == "duvida"        # 2 cm fora, banda de 10 cm
d = decide(3.0, -0.4)
assert (d["veredito"], d["lado"]) == ("fora", "A"), d

CAL = calibracao(cena.envelope())
cam = Camera(CAL)
# a pose sai da homografia e dos intrinsecos
assert np.allclose(cam.centro, cena.CENTRO, atol=1e-6), cam.centro
assert np.allclose(cam.projetar(np.array([3.0, 2.0, 1.5])), cena.pixel(np.array([3.0, 2.0, 1.5])), atol=1e-6)

# distorcao: o pixel corrigido, distorcido de novo, volta ao bruto
K, dist = CAL.K, np.array([-0.3, 0.1, 0.001, -0.002, -0.02])
bruto = np.array([1100.0, 600.0])
x, y = (sem_distorcao(K, dist, bruto) - K[:2, 2]) / K[0, 0]
r2 = x * x + y * y
xd = x * (1 - 0.3 * r2 + 0.1 * r2 ** 2 - 0.02 * r2 ** 3) + 2 * 0.001 * x * y - 0.002 * (r2 + 2 * x * x)
assert abs(xd * K[0, 0] + K[0, 2] - bruto[0]) < 1e-6

# um voo so, com ruido de 1 px: a gravidade fixa a profundidade
pts = cena.toque((6.0, 4.0, 2.5), (0, 0, 0), (8.0, 1.0, 6.0), antes_s=0, depois_s=0.8)
arco = Arco(cam, [(t, *cam.pixel(px)) for t, px in cena.pixels(pts)])
# a altura sai precisa porque a camera ve a bola quase de lado; a profundidade, ao longo do
# raio, e o eixo fraco de uma camera so -- no quique ela nao pesa: no chao, z = 0 fixa o ponto
erro = arco.em(1.4) - pts[12][1]
assert abs(erro[2]) < 0.15 and abs(erro[0]) < 0.25, erro


def rodar(*trajetos, cal=CAL, extra=()):
    """passa os quadros pelo Detector: cada trajeto e [(t, px)] de um objeto"""
    det, decisoes = Detector(), []
    por_t = {}
    for k, tr in enumerate(trajetos):
        for t, px, *info in tr:                          # info: predicted, bbox e confidence do I2
            por_t.setdefault(round(t * cena.FPS), []).append((f"t-ball-{k}", px, *info))
    # o s1 manda um quadro por quadro de camera, com bola ou sem: segue 2 s depois do fim (o
    # contato mal medido espera 1 s pela regra do jogo)
    for n in range(min(por_t), max(por_t) + 2 * int(cena.FPS) + 1):
        d = det.quadro(cal, 1_793_000_000 + n / cena.FPS, por_t.get(n, []) + list(extra))
        if d:
            decisoes.append(d)
    return decisoes


def instante_s(d):
    from datetime import datetime
    return datetime.fromisoformat(d["instante"].replace("Z", "+00:00")).timestamp() - 1_793_000_000


# 1. quique no chao dentro, lado B: um lance, no ponto e no instante
(d,) = rodar(cena.pixels(cena.quique((12.0, 4.5), (6.0, 1.0, -9.0))))
assert (d["veredito"], d["lado"]) == ("dentro", "B"), d
assert np.hypot(d["position_m"][0] - 12.0, d["position_m"][1] - 4.5) < 0.15, d
assert abs(instante_s(d) - 1.0) < 0.02, instante_s(d)

# 2. toque de jogador a 1 m (manchete): a bola desce e sobe, mas no ar -- nao e lance
assert rodar(cena.pixels(cena.toque((5.0, 4.0, 1.0), (4.0, 0.5, -6.0), (2.0, 0.0, 7.0)))) == []

# 3. levantamento a 2,8 m, perto da rede: nao e lance
assert rodar(cena.pixels(cena.toque((8.0, 5.0, 2.8), (1.0, 0.5, -3.0), (0.5, 0.0, 4.0)))) == []

# 4. bola parada no banco e um falso positivo que pisca nao atrapalham
parada = [(t, (200.0, 500.0)) for t, _ in cena.quique((12.0, 4.5), (6.0, 1.0, -9.0))]
(d,) = rodar(cena.pixels(cena.quique((12.0, 4.5), (6.0, 1.0, -9.0))), parada,
             extra=[("t-ball-9", (900.0, 100.0))])
assert d["veredito"] == "dentro", d

# 5. fora pelo fundo: 60 cm alem da linha
(d,) = rodar(cena.pixels(cena.quique((18.6, 3.0), (8.0, 0.0, -10.0))))
assert d["veredito"] == "fora" and 45 < d["distancia_cm"] < 75, d

# 6. a bola some logo depois do chao (rastreio perde): o voo que chega a z = 0 decide
so_chegada = [(t, X) for t, X in cena.quique((10.5, 6.0), (-5.0, 1.0, -8.0)) if t <= 1.0]
# com um arco so a profundidade fica com a incerteza dele: o ponto erra mais, e a banda diz isso
(d,) = rodar(cena.pixels(so_chegada))
erro_cm = 100 * np.hypot(d["position_m"][0] - 10.5, d["position_m"][1] - 6.0)
assert d["veredito"] == "dentro" and erro_cm < 50 and d["banda_cm"] > erro_cm, d

# 7. o segundo quique do mesmo rally nao vira outro lance: a bola ja estava morta
primeiro = cena.quique((12.0, 4.5), (6.0, 1.0, -9.0), depois_s=0.45)
segundo = [(t + 0.95, X) for t, X in cena.quique((14.7, 4.95), (6.0, 1.0, -6.3), antes_s=0.5)]
assert len(rodar(cena.pixels(primeiro + segundo))) == 1

# 8. manchete rente (0,4 m) em que o rastreio perde a bola no toque, e 0,5 s depois o
# levantamento sai alto: a bola estava em jogo, nao e lance
chegada = [(t, X) for t, X in cena.toque((5.0, 4.0, 0.4), (4.0, 0.5, -7.0), (0, 0, 0)) if t <= 1.0]
levantamento = [(t + 0.5, X) for t, X in cena.toque((6.0, 4.5, 2.6), (0, 0, 0), (1.0, 0.3, 5.0), antes_s=0, depois_s=0.8)]
assert rodar(cena.pixels(chegada + levantamento)) == []

print("arbitragem ok")

# o lance traz o pixel do quique no quadro bruto, para o player desenhar: ida e volta da distorcao
cam_d = Camera(calibracao(cena.envelope()))
cam_d.dist = np.array([-0.3, 0.1, 0.001, -0.002, -0.02])
assert np.allclose(cam_d.pixel(cam_d.bruto(np.array([900.0, 500.0]))), [900.0, 500.0], atol=1e-3)
(d,) = rodar(cena.pixels(cena.quique((12.0, 4.5), (6.0, 1.0, -9.0))))
assert np.hypot(*(np.array(d["point_px"]) - cena.pixel(np.array([12.0, 4.5, 0.0])))) < 5, d["point_px"]
print("pixel do lance ok")

# 9. caso real (INV1, 26/11, cal-INV1-1): voo que curva pouco na imagem. com uma camera so a profundidade
# fica mal determinada, e o ajuste livre ia para 2 km a 2000 m/s com o mesmo residuo; o _plausivel
# jogava o voo fora, a cadeia misturava voos e o quique seguinte se perdia. o ajuste fica no ginasio
from arbitragem import FOLGA, _plausivel
from trajetoria import SIGMA_PX
cal_inv1 = calibracao({"source_id": "INV1", "artifact_version": "cal-INV1-1", "payload": {
    "image_width": 1280, "image_height": 720, "intrinsics": {"fx": 769.7, "fy": 769.7, "cx": 640.0, "cy": 360.0},
    "distortion": [0.0, 0.0, 0.0, 0.0, 0.0], "reprojection_rms_cm": 1.21,
    "reference_frame": {"space_id": "quadra-volei-fivb"},
    "homography_px_to_m": [[-0.030710848653834777, -0.044144873077493825, 29.104329917773924],
                           [-0.0005085428048892097, 0.06307650802811629, -37.61652549892246],
                           [6.435142781037535e-05, -0.004894420869720823, 1.0]]}})
cam_inv1 = Camera(cal_inv1)
voo_lento = [(436.5365, 847.5, 192.0), (436.5699, 845.5, 196.0), (436.6033, 843.0, 203.0), (436.6366, 841.5, 208.0),
             (436.67, 839.5, 215.0), (436.7034, 835.5, 225.0), (436.7367, 834.0, 232.0), (436.7701, 832.0, 239.0),
             (436.8035, 829.0, 247.0), (436.8368, 827.0, 256.0), (436.8702, 824.5, 265.0), (436.9036, 820.5, 279.0),
             (436.9369, 818.0, 288.0), (436.9703, 816.0, 298.0), (437.0037, 813.5, 309.0), (437.037, 810.5, 320.0),
             (437.0704, 807.5, 331.0), (437.1038, 804.5, 342.0), (437.1371, 801.5, 353.0), (437.1705, 797.0, 375.0),
             (437.2039, 794.5, 387.0), (437.2372, 791.0, 400.0), (437.2706, 788.0, 412.0)]
arco = Arco(cam_inv1, [(t, *cam_inv1.pixel(np.array([u, v])), "t-ball-0194") for t, u, v in voo_lento])
assert arco.res.max() <= FOLGA * SIGMA_PX and _plausivel(arco), (arco.res.max(), arco.theta)
print("voo lento no ginasio ok")

# 10. quique na imagem (o V): a bola vista descendo e subindo; o bico do V vai ao chao pela homografia
from arbitragem import achar_v, bico_do_v, para_metros
rng = np.random.default_rng(1)
quique_px = [(t, *px) for t, px in cena.pixels(cena.quique((12.0, 4.5), (6.0, 1.0, -9.0)))]
j = achar_v(quique_px)
assert j is not None and abs(quique_px[j][0] - 1.0) <= 1 / cena.FPS, (j, quique_px[j][0] if j is not None else None)
t_c, px, sorteios = bico_do_v(quique_px, j, rng)
erro_cm = 100 * np.hypot(*(np.array(para_metros(CAL, px)) - (12.0, 4.5)))
assert abs(t_c - 1.0) < 0.02 and erro_cm < 10, (t_c, erro_cm)
# 3 quadros sem bola em volta do quique: o bico sai das retas estendidas, com mais incerteza
furado = [p for p in quique_px if not 0.95 < p[0] < 1.06]
t_c2, px2, sorteios2 = bico_do_v(furado, achar_v(furado), rng)
erro2_cm = 100 * np.hypot(*(np.array(para_metros(CAL, px2)) - (12.0, 4.5)))
chao = np.array([para_metros(CAL, s) for s in sorteios2])
assert erro2_cm < 40 and erro2_cm < 3 * 100 * np.sqrt(np.linalg.eigvalsh(np.cov(chao.T)).max()), erro2_cm
# levantamento lento (a bola vem descendo devagar e sobe): tambem e um V na imagem; chao ou jogador
# quem diz e a regra (Detector), aqui so o V
assert achar_v([(t, *px) for t, px in cena.pixels(cena.toque((8.0, 5.0, 2.8), (1.0, 0.5, -3.0), (0.5, 0.0, 4.0)))]) is not None
# bola parada e reta sem curva: nao e V
assert achar_v([(n / 30, 200.0, 500.0 + np.sin(n)) for n in range(30)]) is None
assert achar_v([(n / 30, 200.0 + 3 * n, 300.0 + 4 * n) for n in range(30)]) is None
print("V na imagem ok")


# 11 e 12: com a caixa da bola (I2), o tamanho dela diz a distancia ate a camera. voo curto demais para o
# 3D (menos de MIN_ARCO pontos de um lado): quem decide e o V, e o tamanho separa chao de toque no ar
def com_caixa(pts, semente=0):
    """[(t, px, info)] como o A4 recebe juntando I2 e S1: a caixa do tamanho da bola (21 cm) a essa distancia"""
    saida = []
    for (t, X), (_, px) in zip(pts, cena.pixels(pts, semente=semente)):
        w = cena.K[0, 0] * 0.21 / (cena.P @ np.append(X, 1.0))[2]
        saida.append((t, px, {"predicted": False, "bbox": [px[0] - w / 2, px[1] - w, px[0] + w / 2, px[1]], "confidence": 0.8}))
    return saida


# 11. levantamento a 2,8 m, so 5 quadros depois do toque: no ar pelo tamanho, nao e lance
curto = [(t, X) for t, X in cena.toque((8.0, 5.0, 2.8), (1.0, 0.5, -3.0), (0.5, 0.0, 4.0)) if t <= 1.0 + 5 / cena.FPS]
assert rodar(com_caixa(curto)) == []
# 12. quique com so 5 quadros de cada lado e nada antes: o 3D nao ve, o V sim. o V nao sabe se a bola estava
# em jogo (bola morta quicando faz o mesmo V): o lance sai em duvida, nao soma ponto sozinho, com o ponto do
# bico e o que a imagem diz, para o arbitro confirmar
curto = [(t, X) for t, X in cena.quique((12.0, 4.5), (6.0, 1.0, -9.0)) if abs(t - 1.0) <= 5 / cena.FPS]
(d,) = rodar(com_caixa(curto))
assert (d["metodo"], d["veredito"], d["veredito_imagem"]) == ("v_imagem", "duvida", "dentro"), d
assert np.hypot(d["position_m"][0] - 12.0, d["position_m"][1] - 4.5) < 0.15 and abs(instante_s(d) - 1.0) < 0.02, d
assert d["motivo"], d
# a bola some 2 quadros depois do chao: o 3D decide pelo voo que chega (cenario 6), o V da o ponto
so_chegada = [(t, X) for t, X in cena.quique((10.5, 6.0), (-5.0, 1.0, -8.0)) if t <= 1.0 + 4 / cena.FPS]
(d,) = rodar(com_caixa(so_chegada))
assert d["metodo"] == "v_imagem" and d["veredito"] == "dentro", d
assert np.hypot(d["position_m"][0] - 10.5, d["position_m"][1] - 6.0) < 0.15 and abs(instante_s(d) - 1.0) < 0.02, d
# e o quique visto inteiro: o 3D confirma o chao na hora e o ponto e o do V
(d,) = rodar(com_caixa(cena.quique((12.0, 4.5), (6.0, 1.0, -9.0))))
assert d["metodo"] == "v_imagem", d
print("V no detector ok")

# 13. o I2 perde o rastro no quique e abre outro track_id (a direcao muda de repente, o filtro dele nao
# acompanha): o V segue a bola pelo movimento, como o 3D, e nao pelo track_id
inteiro = com_caixa(cena.quique((12.0, 4.5), (6.0, 1.0, -9.0)))
antes, depois = [p for p in inteiro if p[0] < 1.0], [p for p in inteiro if p[0] >= 1.0]
(d,) = rodar(antes, depois)
assert d["metodo"] == "v_imagem" and np.hypot(d["position_m"][0] - 12.0, d["position_m"][1] - 4.5) < 0.15, d
print("V com o rastro quebrado ok")

# 14. o sacador quicando a bola parada atras da linha: tres quiques no mesmo lugar nao sao fim de rally (a
# bola em jogo chega de um voo e o quique seguinte cai longe; a quicada volta ao mesmo ponto)
quicada = []
for t0 in (1.0, 1.7, 2.4):
    quicada += [(t + t0 - 1.0, X) for t, X in cena.quique((21.0, 4.0), (0.0, 0.0, -4.0)) if abs(t - 1.0) <= 0.2]
assert rodar(com_caixa(quicada)) == []
print("quique no mesmo lugar ok")
