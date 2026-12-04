"""python test_jogadores.py -- quem e jogador, a metade e o numero; e a malha do chao do player"""
import os
import tempfile

os.environ.setdefault("A4_DADOS_DIR", tempfile.mkdtemp())  # as partidas do teste nao vao para back/dados

import numpy as np

import main
from arbitragem import Calibracao
from jogadores import Jogadores

# quadra de praia 16 x 8: dois jogadores de cada lado, um arbitro no poste, um gandula longe e a torcida
j = Jogadores(16.0, 8.0)
q = j.quadro([("t1", (0, 0), (3.0, 2.0), None), ("t2", (0, 0), (4.0, 6.0), None),
              ("t3", (0, 0), (12.0, 3.0), None), ("t4", (0, 0), (13.0, 5.0), None),
              ("arb", (0, 0), (8.2, -1.0), None), ("torcida", (0, 0), (8.0, 20.0), None),
              ("gandula", (0, 0), (-2.5, 9.5), None)])
assert [(x["numero"], x["metade"], x["track_id"]) for x in q] == [
    (1, "A", "t1"), (2, "A", "t2"), (3, "B", "t3"), (4, "B", "t4")], q
# o I2 troca os track_id de t1 e t2 quando eles se cruzam: o numero segue a posicao, nao o id
q = j.quadro([("t2", (0, 0), (3.2, 2.1), None), ("t1", (0, 0), (4.1, 5.8), None)])
assert [(x["numero"], x["track_id"]) for x in q] == [(1, "t2"), (2, "t1")], q
# um terceiro na metade (o sacador do outro lado nao conta, ele fica na outra metade): ficam os 2 do meio
q = j.quadro([("t1", (0, 0), (3.0, 2.0), None), ("t2", (0, 0), (4.0, 6.0), None), ("g", (0, 0), (-2.8, 7.0), None)])
assert {x["track_id"] for x in q} == {"t1", "t2"}, q
print("jogadores ok")

# malha: com a homografia de escala (1 px = 1 cm), a quadra de praia vai de (0, 0) a (1600, 800) px
main.calibracoes["T"] = Calibracao("T", "cal-t", np.eye(3), np.zeros(5), np.diag([0.01, 0.01, 1.0]), 1.0, "e", 1920, 1080)
m = main.malha("T", "areia")
assert m["quadra"] == [[0.0, 0.0], [1600.0, 0.0], [1600.0, 800.0], [0.0, 800.0], [0.0, 0.0]], m["quadra"]
assert m["rede"] == [[800.0, 0.0], [800.0, 800.0]] and len(m["grade"]) == (16 + 5) + (8 + 5), m
print("malha do chao ok")
