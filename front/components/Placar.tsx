import type { Lado, Partida } from "@/lib/api";
import s from "./Placar.module.css";

/** Placar grande, legivel a distancia. So mostra; o calculo vem pronto do back, inclusive a troca de quadra. */
interface Props {
  partida: Partida;
  aoInverter?: () => void;
  aoMarcar?: (time: Lado) => void; // ponto marcado a mao: o rally que o sistema nao decidiu
}

export default function Placar({ partida, aoInverter, aoMarcar }: Props) {
  const { sets, pontos, saque, vencedor } = partida.placar;
  const naA = partida.placar.na_metade_a ?? "A";
  const metade = (t: Lado): Lado => (t === naA ? "A" : "B");
  const aberta = !partida.encerrada && !vencedor;
  const total = partida.regra.sets_para_vencer;
  const nomeVencedor = vencedor === "A" ? partida.time_a : partida.time_b;
  const estado = vencedor ? `Vitória de ${nomeVencedor}` : partida.encerrada ? "Partida encerrada" : "Ao vivo";
  return (
    <section className={s.placar} aria-label="Placar">
      <Time nome={partida.time_a} pontos={pontos.A} sets={sets.A} total={total} sacando={saque === "A"} metade={metade("A")}
        aoMarcar={aberta && aoMarcar ? () => aoMarcar("A") : undefined} />
      <div className={s.meio}>
        <span className={s.set}>{vencedor ? "FIM" : `${sets.A + sets.B + 1}º SET`}</span>
        <span className={s.x}>×</span>
        <span className={s.estado}>{estado}</span>
        <span className={s.modalidade}>
          {partida.campeonato ? `${partida.campeonato.nome} · ` : ""}{partida.modalidade === "areia" ? "Areia" : "Quadra"}
        </span>
        {/* altura reservada: o placar nao pula quando o aviso aparece */}
        <span className={partida.placar.troca && !vencedor ? s.troca : s.semTroca}>Troca de quadra</span>
        {aoInverter && !partida.encerrada && !vencedor && (
          <button type="button" className="botao" onClick={aoInverter}>Inverter lados</button>
        )}
      </div>
      <Time nome={partida.time_b} pontos={pontos.B} sets={sets.B} total={total} sacando={saque === "B"} metade={metade("B")}
        aoMarcar={aberta && aoMarcar ? () => aoMarcar("B") : undefined} />
    </section>
  );
}

interface PropsTime { nome: string; pontos: number; sets: number; total: number; sacando: boolean; metade: Lado; aoMarcar?: () => void }

function Time({ nome, pontos, sets, total, sacando, metade, aoMarcar }: PropsTime) {
  return (
    <div className={s.time}>
      <span className={s.nome}>{nome}</span>
      <span className={s.metade}>na metade {metade}</span>
      {/* altura reservada: o placar nao pula quando o saque troca de lado */}
      <span className={sacando ? s.saque : s.semSaque}>
        <b aria-hidden="true" /> Saque
      </span>
      <span className={s.pontos} aria-label={`${pontos} pontos`}>{pontos}</span>
      <span className={s.sets}>
        Sets
        <span className={s.bolinhas} aria-hidden="true">
          {Array.from({ length: total }, (_, i) => (
            <b key={i} className={i < sets ? s.ligada : undefined} />
          ))}
        </span>
        {sets}
      </span>
      {aoMarcar && <button type="button" className={s.marcar} onClick={aoMarcar}>+ Ponto</button>}
    </div>
  );
}
