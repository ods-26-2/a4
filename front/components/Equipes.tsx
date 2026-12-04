"use client";

import { useState, type FormEvent } from "react";
import { criarEquipe, removerEquipe, type Equipe } from "@/lib/api";
import f from "./Formulario.module.css";
import s from "./Equipes.module.css";

interface Props {
  equipes: Equipe[];
  aoMudar: () => void;
  aviso: (t: string) => void;
}

/**
 * Cadastro das duplas. A partida guarda o nome do time: com o mesmo nome de uma equipe daqui, ela mostra os
 * jogadores. Por isso o back recusa dois nomes iguais.
 */
export default function Equipes({ equipes, aoMudar, aviso }: Props) {
  const [nome, setNome] = useState("");
  const [j1, setJ1] = useState("");
  const [j2, setJ2] = useState("");
  const [removendo, setRemovendo] = useState<string | null>(null);
  const sugestao = j1.trim() && j2.trim() ? `${j1.trim()}/${j2.trim()}` : "";

  async function cadastrar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    try {
      const nova = await criarEquipe({ nome: nome.trim() || sugestao, jogadores: [j1.trim(), j2.trim()] });
      aviso(`Equipe ${nova.nome} cadastrada`);
      setNome(""); setJ1(""); setJ2("");
      aoMudar();
    } catch (err) {
      aviso(String(err));
    }
  }

  async function remover(eq: Equipe) {
    try {
      await removerEquipe(eq.id);
      aviso(`Equipe ${eq.nome} removida`);
      setRemovendo(null);
      aoMudar();
    } catch (err) {
      aviso(String(err));
    }
  }

  return (
    <>
      <section className="painel" aria-label="Equipes cadastradas">
        <h2>Equipes</h2>
        {equipes.length === 0 ? (
          <p className={s.vazio}>Nenhuma equipe cadastrada. Cadastre a primeira dupla abaixo.</p>
        ) : (
          <ul className={s.lista}>
            {equipes.map((eq) => (
              <li key={eq.id}>
                <span className={s.nome}>{eq.nome}</span>
                <span className={s.jogadores}>{eq.jogadores.join(" e ")}</span>
                {removendo === eq.id ? (
                  <span className={s.confirma}>
                    <button className="botao perigo" onClick={() => remover(eq)}>Sim, remover</button>
                    <button className="botao" onClick={() => setRemovendo(null)}>Cancelar</button>
                  </span>
                ) : (
                  <button className={s.remover} onClick={() => setRemovendo(eq.id)}>Remover</button>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="painel" aria-label="Cadastrar equipe">
        <h2>Cadastrar equipe</h2>
        <form className={f.form} onSubmit={cadastrar}>
          <div className={f.campos}>
            <label className={f.campo}>Jogador 1
              <input value={j1} maxLength={60} required onChange={(e) => setJ1(e.target.value)} />
            </label>
            <label className={f.campo}>Jogador 2
              <input value={j2} maxLength={60} required onChange={(e) => setJ2(e.target.value)} />
            </label>
            <label className={f.campo}>Nome da equipe
              <input value={nome} maxLength={80} placeholder={sugestao || "Jogador 1/Jogador 2"}
                onChange={(e) => setNome(e.target.value)} />
              <span className={f.dica}>Vazio, fica o nome dos dois jogadores. É o nome que aparece no placar.</span>
            </label>
          </div>
          <div><button className="botao pri" type="submit">Cadastrar equipe</button></div>
        </form>
      </section>
    </>
  );
}
