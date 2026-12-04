"use client";

import Link from "next/link";
import { useState } from "react";
import { encerrarPartida, type Lado, type ResumoPartida } from "@/lib/api";
import { NOMES_MODALIDADE } from "@/lib/modalidade";
import s from "./Partidas.module.css";

interface Props {
  partidas: ResumoPartida[] | null; // null: ainda carregando
  aoAbrir: (id: string) => void;
  aoMudar: () => void;
  aviso: (t: string) => void;
}

const quando = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—";

/** As partidas em andamento como placares pequenos (clicar abre) e o historico das encerradas. */
export default function Partidas({ partidas, aoAbrir, aoMudar, aviso }: Props) {
  if (partidas === null) return <p className={s.vazio}>Carregando as partidas…</p>;
  const aoVivo = partidas.filter((p) => !p.encerrada);
  const encerradas = partidas.filter((p) => p.encerrada);
  return (
    <>
      <section className="painel" aria-label="Partidas em andamento">
        <h2>Em andamento</h2>
        {aoVivo.length === 0 ? (
          <p className={s.vazio}>Nenhuma partida em andamento. Crie uma em Nova partida.</p>
        ) : (
          <div className={s.grade}>
            {aoVivo.map((p) => <AoVivo key={p.id} p={p} aoAbrir={aoAbrir} aoMudar={aoMudar} aviso={aviso} />)}
          </div>
        )}
      </section>

      <section className="painel" aria-label="Partidas encerradas">
        <h2>Encerradas</h2>
        {encerradas.length === 0 ? (
          <p className={s.vazio}>As partidas encerradas aparecem aqui.</p>
        ) : (
          <ul className={s.historico}>
            {encerradas.map((p) => (
              <li key={p.id}>
                <span className={s.quando}>{quando(p.criada_em)}</span>
                <span className={s.confronto}>
                  <Nome p={p} lado="A" /> <b>{p.placar.sets.A} × {p.placar.sets.B}</b> <Nome p={p} lado="B" />
                </span>
                <span className={s.info}>
                  {NOMES_MODALIDADE[p.modalidade]} · {p.lances} {p.lances === 1 ? "lance" : "lances"}
                  {p.campeonato ? ` · ${p.campeonato.nome}` : ""}
                </span>
                <Link className={s.rever} href={`/?partida=${encodeURIComponent(p.id)}`}>Rever</Link>
              </li>
            ))}
          </ul>
        )}
      </section>
    </>
  );
}

function Nome({ p, lado }: { p: ResumoPartida; lado: Lado }) {
  const nome = lado === "A" ? p.time_a : p.time_b;
  return <span className={p.placar.vencedor === lado ? s.vencedor : undefined}>{nome}</span>;
}

interface PropsAoVivo { p: ResumoPartida; aoAbrir: (id: string) => void; aoMudar: () => void; aviso: (t: string) => void }

function AoVivo({ p, aoAbrir, aoMudar, aviso }: PropsAoVivo) {
  const [confirmando, setConfirmando] = useState(false);

  async function encerrar() {
    try {
      await encerrarPartida(p.id);
      aviso(`Partida ${p.time_a} × ${p.time_b} encerrada`);
      aoMudar();
    } catch (err) {
      aviso(String(err));
    }
  }

  return (
    <article className={s.placar}>
      <header className={s.cabeca}>
        <span className={s.vivo}><i aria-hidden="true" /> Ao vivo</span>
        <span>{NOMES_MODALIDADE[p.modalidade]} · câmera {p.source_id}</span>
      </header>
      <button type="button" className={s.times} onClick={() => aoAbrir(p.id)}
        aria-label={`Abrir ${p.time_a} contra ${p.time_b}`}>
        {(["A", "B"] as const).map((l) => (
          <span key={l} className={s.time}>
            <span className={s.nome}>{l === "A" ? p.time_a : p.time_b}</span>
            <span className={s.sets} aria-label={`${p.placar.sets[l]} sets`}>
              {Array.from({ length: p.modalidade === "areia" ? 2 : 3 }, (_, i) => (
                <b key={i} className={i < p.placar.sets[l] ? s.ligada : undefined} />
              ))}
            </span>
            <span className={s.pontos}>{p.placar.pontos[l]}</span>
          </span>
        ))}
      </button>
      {confirmando ? (
        <div className={s.confirma}>
          <span>Encerrar {p.time_a} × {p.time_b}? A partida para de receber lances.</span>
          <div className={s.acoes}>
            <button className="botao perigo" onClick={encerrar}>Sim, encerrar</button>
            <button className="botao" onClick={() => setConfirmando(false)}>Cancelar</button>
          </div>
        </div>
      ) : (
        <div className={s.acoes}>
          <button className="botao pri" onClick={() => aoAbrir(p.id)}>Abrir</button>
          <button className="botao perigo" onClick={() => setConfirmando(true)}>Encerrar</button>
        </div>
      )}
    </article>
  );
}
