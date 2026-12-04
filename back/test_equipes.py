"""python test_equipes.py -- cadastro de equipes (nome e os 2 jogadores) e a lista de partidas da pagina inicial"""
import os
import tempfile

os.environ.setdefault("A4_DADOS_DIR", tempfile.mkdtemp())  # as partidas do teste nao vao para back/dados

from fastapi import HTTPException
from pydantic import ValidationError

import main

# cadastro: nome e os 2 jogadores, sem espaco sobrando; a lista vem da mais nova; fica gravado no disco
e = main.criar_equipe(main.NovaEquipe(nome=" Renato/André ", jogadores=[" Renato ", "André"]))
assert e["nome"] == "Renato/André" and e["jogadores"] == ["Renato", "André"] and e["id"], e
main.criar_equipe(main.NovaEquipe(nome="Vilsomar/Dudu", jogadores=["Vilsomar", "Dudu"]))
assert [x["nome"] for x in main.listar_equipes()] == ["Vilsomar/Dudu", "Renato/André"]
assert main.ARQUIVO_EQUIPES.is_file()

# a partida liga a equipe pelo nome do time: dois nomes iguais (sem olhar maiuscula) confundiriam a ligacao
try:
    main.criar_equipe(main.NovaEquipe(nome="renato/andré", jogadores=["a", "b"]))
    raise AssertionError("nome repetido deveria ser recusado")
except HTTPException as x:
    assert x.status_code == 409, x

# a dupla de praia tem 2 jogadores
for ruim in (["so um"], ["a", "b", "c"], ["a", "  "]):
    try:
        main.NovaEquipe(nome="X", jogadores=ruim)
        raise AssertionError(f"{ruim} deveria ser recusado")
    except ValidationError:
        pass

# a partida cujo time tem o nome de uma equipe mostra os jogadores dela
p = main.nova_partida("Renato/André", "Time sem cadastro", "INV1", modalidade="areia")
assert main.visao(p)["jogadores_times"] == {"A": ["Renato", "André"], "B": []}, main.visao(p)["jogadores_times"]
assert p["criada_em"], p

# remover, e o que sobra volta igual do disco
main.remover_equipe(e["id"])
assert [x["nome"] for x in main.listar_equipes()] == ["Vilsomar/Dudu"]
try:
    main.remover_equipe("nao-existe")
    raise AssertionError("remover o que nao existe deveria dar 404")
except HTTPException as x:
    assert x.status_code == 404, x
main.equipes.clear()
main.carregar_equipes()
assert [x["nome"] for x in main.listar_equipes()] == ["Vilsomar/Dudu"]
print("equipes ok")

# lista de partidas da pagina inicial: as em andamento primeiro, depois as encerradas, a mais nova primeiro em
# cada grupo, com o resumo do placar
velha = main.nova_partida("V1", "V2", "cam0")
main.encerrar(velha["id"])
nova = main.nova_partida("N1", "N2", "cam1", modalidade="areia")
nova["decisoes"] = [{"veredito": "fora", "lado": "A", "anulada": False}]
lista = main.listar_partidas()
ids = [x["id"] for x in lista]
assert ids.index(nova["id"]) < ids.index(p["id"]) < ids.index(velha["id"]), ids
r = next(x for x in lista if x["id"] == nova["id"])
assert r["time_a"] == "N1" and r["modalidade"] == "areia" and r["source_id"] == "cam1" and not r["encerrada"], r
assert r["lances"] == 1 and r["placar"]["pontos"] == {"A": 1, "B": 0} and r["criada_em"], r
assert "decisoes" not in r                      # so o resumo: a lista nao carrega todos os lances
print("lista de partidas ok")
