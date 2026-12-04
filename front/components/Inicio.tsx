"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import Campeonato from "@/components/Campeonato";
import EditorZonas from "@/components/EditorZonas";
import Equipes from "@/components/Equipes";
import NovaPartida from "@/components/NovaPartida";
import Partidas from "@/components/Partidas";
import { useAviso } from "@/hooks/useAviso";
import { listarEquipes, listarPartidas, type Equipe, type ResumoPartida } from "@/lib/api";
import p from "@/app/page.module.css";
import s from "./Inicio.module.css";

type Aba = "partidas" | "campeonatos" | "equipes" | "cameras";
const ABAS: [Aba, string][] = [["partidas", "Partidas"], ["campeonatos", "Campeonatos"], ["equipes", "Equipes"], ["cameras", "Câmeras"]];

/** A pagina inicial: o que esta em jogo, o historico, campeonatos, equipes e cameras. A partida abre em /?partida=. */
export default function Inicio() {
  const [aba, setAba] = useState<Aba>("partidas");
  const [partidas, setPartidas] = useState<ResumoPartida[] | null>(null);
  const [equipes, setEquipes] = useState<Equipe[]>([]);
  const [offline, setOffline] = useState(false);
  const [campeonatoId, setCampeonatoId] = useState<string | null>(null);
  const [versao, setVersao] = useState(0);             // muda depois de criar, encerrar, cadastrar: le de novo
  const { aviso, avisar } = useAviso();
  const router = useRouter();
  const abrirPartida = (id: string) => router.push(`/?partida=${encodeURIComponent(id)}`);
  const atualizar = () => setVersao((v) => v + 1);

  useEffect(() => {
    let ativo = true;
    async function ler() {
      try {
        const [ps, es] = await Promise.all([listarPartidas(), listarEquipes()]);
        if (!ativo) return;
        setPartidas(ps);
        setEquipes(es);
        setOffline(false);
      } catch {
        if (ativo) setOffline(true);
      }
    }
    void ler();
    const t = setInterval(ler, 3000);                 // o placar das partidas ao vivo anda sozinho
    return () => { ativo = false; clearInterval(t); };
  }, [versao]);

  return (
    <div className={p.pagina}>
      <header className={p.barra}>
        <h1>A4 · Arbitragem</h1>
        <nav className={p.abas} aria-label="Seções">
          {ABAS.map(([id, nome]) => (
            <button key={id} aria-current={aba === id} onClick={() => setAba(id)}>{nome}</button>
          ))}
        </nav>
        <span className={`${p.conexao} ${offline ? p.offline : ""}`}>
          <i />{offline ? "Sem conexão com o back" : "Ligado ao back"}
        </span>
      </header>

      {aba === "partidas" && (
        <div className={s.corpo}>
          <div className={s.coluna}><Partidas partidas={partidas} aoAbrir={abrirPartida} aoMudar={atualizar} aviso={avisar} /></div>
          <NovaPartida equipes={equipes} aoCriar={(nova) => abrirPartida(nova.id)} aviso={avisar} />
        </div>
      )}
      {aba === "campeonatos" && (
        <Campeonato campeonatoId={campeonatoId} aoEscolher={setCampeonatoId} aoAbrirPartida={abrirPartida} aviso={avisar} />
      )}
      {aba === "equipes" && <Equipes equipes={equipes} aoMudar={atualizar} aviso={avisar} />}
      {aba === "cameras" && <EditorZonas sourceInicial="INV1" aviso={avisar} />}

      {aviso && <div className={p.aviso} role="status">{aviso}</div>}
    </div>
  );
}
