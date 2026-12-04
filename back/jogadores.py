"""jogadores na quadra: quem e jogador, de que metade e qual numero

o I1 detecta toda pessoa (arbitros, gandulas, torcida) e o S1 da o pe dela em metros. jogador e quem esta
na area de jogo (quadra mais a zona livre, menos o poste da rede, onde ficam os arbitros); em cada metade
ficam os dois mais perto do meio dela. o numero (1 e 2 na metade A, 3 e 4 na B) segue o jogador de um
quadro para o outro pelo mais perto: o track_id do I2 troca quando um jogador passa na frente do outro.
"""
import math

MARGEM_M = 3.0   # zona livre que entra: o sacador fica atras da linha de fundo (FIVB: zona livre de 5 m)
POSTE_M = 1.2    # fora da quadra e perto da linha da rede: os dois arbitros


class Jogadores:
    def __init__(self, comprimento, largura):
        self.L, self.W = comprimento, largura
        self.ultimo = {}                                  # numero -> (x, y) do ultimo quadro em que apareceu

    def na_area(self, x, y):
        if not (-MARGEM_M <= x <= self.L + MARGEM_M and -MARGEM_M <= y <= self.W + MARGEM_M):
            return False
        return not (abs(x - self.L / 2) < POSTE_M and (y < 0 or y > self.W))

    def quadro(self, pessoas):
        """pessoas: [(track_id, px, (x, y) em m, bbox ou None)] -> jogadores do quadro, cada um
        {"numero", "metade", "track_id", "px", "m", "bbox"}"""
        saida = []
        for metade, numeros in (("A", (1, 2)), ("B", (3, 4))):
            meio = (self.L / 4 if metade == "A" else 3 * self.L / 4, self.W / 2)
            lado = [p for p in pessoas if self.na_area(*p[2]) and (p[2][0] < self.L / 2) == (metade == "A")]
            # os dois do meio, em ordem de y: sem posicao anterior, o numero menor e o mais perto da camera
            lado = sorted(sorted(lado, key=lambda p: math.dist(p[2], meio))[:2], key=lambda p: p[2][1])
            # o par (pessoa, numero) mais perto primeiro; numero sem posicao anterior aceita qualquer um
            pares = sorted((math.dist(p[2], self.ultimo[n]) if n in self.ultimo else math.inf, i, n)
                           for i, p in enumerate(lado) for n in numeros)
            usadas, dados = set(), set()
            for _, i, n in pares:
                if i in usadas or n in dados:
                    continue
                usadas.add(i)
                dados.add(n)
                tid, px, m, bbox = lado[i]
                self.ultimo[n] = tuple(m)
                saida.append({"numero": n, "metade": metade, "track_id": tid, "px": list(px),
                              "m": [round(float(m[0]), 2), round(float(m[1]), 2)], "bbox": bbox})
        return sorted(saida, key=lambda j: j["numero"])

