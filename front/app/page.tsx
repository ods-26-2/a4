"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import Inicio from "@/components/Inicio";
import LanceAtual from "@/components/LanceAtual";
import ListaLances from "@/components/ListaLances";
import Placar from "@/components/Placar";
import Quadra from "@/components/Quadra";
import ReplayCamera from "@/components/ReplayCamera";
import { usePartida } from "@/hooks/usePartida";
import { useAviso } from "@/hooks/useAviso";
import { corrigir, desfazer, inverterLados, marcarPonto, type DeteccaoP6, type Veredito } from "@/lib/api";
import s from "./page.module.css";

const OPERADOR = "arbitro"; // TODO: vem do login quando existir

/** / e a pagina inicial (partidas, campeonatos, equipes, cameras); /?partida=<id> e a tela da partida. o
 * endereco so existe no navegador: o Suspense deixa o resto pre-renderizar enquanto ele nao chega */
export default function Home() {
  return <Suspense fallback={null}><Telas /></Suspense>;
}

function Telas() {
  const partidaId = useSearchParams().get("partida");
  return partidaId ? <TelaPartida key={partidaId} id={partidaId} /> : <Inicio />;
}

/**
 * Tela do arbitro numa partida. Aqui so mora o estado da tela (qual lance) e a ligacao entre componentes e
 * API; cada bloco visual esta em components/.
 */
function TelaPartida({ id }: { id: string }) {
  const [escolhido, setEscolhido] = useState<string>();
  const [cena, setCena] = useState<DeteccaoP6 | null>(null); // o quadro que o player mostra, para o campinho
  const { partida, offline, trocar } = usePartida(id);
  const { aviso, avisar } = useAviso();

  // sem escolha (ou escolha que sumiu), o foco acompanha o lance mais novo
  const lance = partida?.decisoes.find((d) => d.decisao_id === escolhido) ?? partida?.decisoes.at(-1);

  // o back devolve erro como excecao; mostramos como aviso em vez de quebrar a tela
  const tentar = (f: () => Promise<unknown>, ok: string) =>
    f().then(() => avisar(ok)).catch((e) => avisar(String(e)));

  const aoCorrigir = (v: Veredito) =>
    lance && tentar(() => corrigir(lance.decisao_id, v, OPERADOR), `Lance: ${v}. Placar recalculado.`);
  const aoDesfazer = () =>
    lance && tentar(() => desfazer(lance.decisao_id).then(trocar), "Ponto desfeito. Placar recalculado.");

  return (
    <div className={s.pagina}>
      <header className={s.barra}>
        <Link className={s.voltar} href="/">← Partidas</Link>
        <h1>A4 · Arbitragem</h1>
        <span className={`${s.conexao} ${offline ? s.offline : ""}`}>
          <i />{offline ? "Sem conexão com o back" : "Ligado ao back"}
        </span>
      </header>

      {!partida ? (
        <p className={s.vazio}>{offline ? "Sem conexão com o back. Ele está rodando?" : "Conectando…"}</p>
      ) : (
        <>
          <Placar partida={partida} aoInverter={() =>
            tentar(() => inverterLados(partida.id, OPERADOR), "Lados invertidos a partir do próximo lance.")}
            aoMarcar={(time) => tentar(() => marcarPonto(partida.id, time, OPERADOR),
              `Ponto marcado para ${time === "A" ? partida.time_a : partida.time_b}.`)} />
          <div className={s.corpo}>
            <div className={s.coluna}>
              {lance ? (
                <LanceAtual d={lance} aoCorrigir={aoCorrigir} aoDesfazer={aoDesfazer} times={{ A: partida.time_a, B: partida.time_b }} />
              ) : (
                <p className="painel">Nenhum lance ainda. O primeiro quique decidido aparece aqui.</p>
              )}
              <Quadra d={lance} cena={cena} modalidade={partida.modalidade}
                nomes={(partida.placar.na_metade_a ?? "A") === "A" ? { A: partida.time_a, B: partida.time_b } : { A: partida.time_b, B: partida.time_a }} />
              <ReplayCamera lance={lance} aviso={avisar} partida={partida} aoCena={setCena} />
            </div>
            <ListaLances decisoes={partida.decisoes} selecionada={lance?.decisao_id} aoSelecionar={setEscolhido} />
          </div>
        </>
      )}

      {aviso && <div className={s.aviso} role="status">{aviso}</div>}
    </div>
  );
}
