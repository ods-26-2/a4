"use client";

import { useState, type FormEvent } from "react";
import { criarPartida, type Equipe, type Lado, type Modalidade, type Partida } from "@/lib/api";
import { NOMES_MODALIDADE, REGRAS } from "@/lib/modalidade";
import s from "./Formulario.module.css";

interface Props {
  equipes: Equipe[];
  aoCriar: (p: Partida) => void;
  aviso: (t: string) => void;
}

/**
 * Partida avulsa. O nome do time sugere as equipes cadastradas (datalist do navegador), mas aceita
 * qualquer nome: a partida guarda o nome, e mostra os jogadores quando ele e de uma equipe cadastrada.
 */
export default function NovaPartida({ equipes, aoCriar, aviso }: Props) {
  const [modalidade, setModalidade] = useState<Modalidade>("areia");
  const [timeA, setTimeA] = useState("");
  const [timeB, setTimeB] = useState("");
  const jogadores = (nome: string) =>
    equipes.find((e) => e.nome.toLocaleLowerCase() === nome.trim().toLocaleLowerCase())?.jogadores;

  async function criar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    try {
      aoCriar(await criarPartida({
        time_a: timeA.trim() || "Time A",
        time_b: timeB.trim() || "Time B",
        source_id: String(f.get("source_id")),
        modalidade,
        saque_inicial: f.get("saque_inicial") as Lado,
      }));
    } catch (err) {
      aviso(String(err));
    }
  }

  return (
    <section className="painel" aria-label="Nova partida">
      <h2>Nova partida</h2>
      <form className={s.form} onSubmit={criar}>
        <datalist id="equipes-cadastradas">
          {equipes.map((e) => <option key={e.id} value={e.nome} />)}
        </datalist>
        <div className={s.campos}>
          {([["Time A", timeA, setTimeA], ["Time B", timeB, setTimeB]] as const).map(([rotulo, valor, mudar]) => (
            <label key={rotulo} className={s.campo}>{rotulo}
              <input list="equipes-cadastradas" value={valor} maxLength={80} placeholder="Escolha ou digite"
                onChange={(e) => mudar(e.target.value)} />
              <span className={s.dica}>{jogadores(valor)?.join(" e ") ?? "Equipe sem cadastro"}</span>
            </label>
          ))}
          <label className={s.campo}>Modalidade
            <select value={modalidade} onChange={(e) => setModalidade(e.target.value as Modalidade)}>
              {(Object.keys(NOMES_MODALIDADE) as Modalidade[]).map((m) => (
                <option key={m} value={m}>{NOMES_MODALIDADE[m]}</option>
              ))}
            </select>
            <span className={s.dica}>{REGRAS[modalidade]}</span>
          </label>
          <label className={s.campo}>Começa sacando
            <select name="saque_inicial">
              <option value="A">{timeA.trim() || "Time A"}</option>
              <option value="B">{timeB.trim() || "Time B"}</option>
            </select>
          </label>
          <label className={s.campo}>Câmera
            {/* INV1: a camera do I1 da Jetson, que publica com o nome da equipe (A4_I1_SQUAD) */}
            <select name="source_id"><option>INV1</option><option>cam0</option><option>cam1</option></select>
          </label>
        </div>
        <div><button className="botao pri" type="submit">Criar e abrir</button></div>
      </form>
    </section>
  );
}
