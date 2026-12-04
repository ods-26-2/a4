import type { Decisao, DeteccaoP6, Lado, Modalidade } from "@/lib/api";
import { COR_METADE, MEDIDAS } from "@/lib/modalidade";
import s from "./Quadra.module.css";

// 1 m = 20 unidades do desenho, com 2 m de margem
const M = 20, MARGEM = 2 * M;

interface Props {
  d?: Decisao;
  cena: DeteccaoP6 | null; // o quadro que o player mostra agora
  modalidade: Modalidade;
  nomes: Record<Lado, string>; // o time que esta em cada metade agora
}

/**
 * Quadra vista de cima, na orientacao da camera: x de 0 ao comprimento da esquerda para a direita,
 * y = 0 (lateral proxima) embaixo. Mostra o quadro do player (jogadores numerados, bola do voo com a
 * altura) e o ultimo lance com o circulo da banda de erro.
 * Lance sem position_m (o mock) fica no centro do lado, afastado da linha pela distancia.
 */
export default function Quadra({ d, cena, modalidade, nomes }: Props) {
  const [comp, larg] = MEDIDAS[modalidade];
  const L = comp * M, A = larg * M;
  const ponto = (x: number, y: number) => [MARGEM + x * M, MARGEM + (larg - y) * M];
  const bola = cena?.bola_m;

  return (
    <section className="painel" aria-label="Quadra vista de cima">
      <h2>Quadra · {comp} × {larg} m</h2>
      <svg className={s.svg} viewBox={`0 0 ${L + 2 * MARGEM} ${A + 2 * MARGEM}`} role="img"
        aria-label={d ? `Quique a ${Math.abs(d.distancia_cm)} cm da linha, lado ${d.lado}` : "Quadra"}>
        <rect width={L + 2 * MARGEM} height={A + 2 * MARGEM} fill="var(--surface2)" rx="8" />
        <rect x={MARGEM} y={MARGEM} width={L} height={A} fill="var(--quadra)" stroke="var(--quadra-linha)" strokeWidth="2" />
        <line x1={MARGEM + L / 2} y1={MARGEM - 6} x2={MARGEM + L / 2} y2={MARGEM + A + 6} stroke="var(--quadra-linha)" strokeWidth="3" />
        {modalidade === "quadra" && (
          // linhas de ataque, a 3 m da rede (a areia nao tem)
          <>
            <line x1={MARGEM + L / 2 - 3 * M} y1={MARGEM} x2={MARGEM + L / 2 - 3 * M} y2={MARGEM + A} stroke="var(--quadra-linha)" opacity=".5" />
            <line x1={MARGEM + L / 2 + 3 * M} y1={MARGEM} x2={MARGEM + L / 2 + 3 * M} y2={MARGEM + A} stroke="var(--quadra-linha)" opacity=".5" />
          </>
        )}
        <text x={MARGEM + L / 4} y={MARGEM + A + 28} textAnchor="middle" className={s.lado}>A · {nomes.A}</text>
        <text x={MARGEM + (3 * L) / 4} y={MARGEM + A + 28} textAnchor="middle" className={s.lado}>B · {nomes.B}</text>
        {d && d.veredito !== "ponto" && <Lance d={d} ponto={ponto} larg={larg} />}
        {cena?.jogadores?.map((j) => {
          const [cx, cy] = ponto(j.m[0], j.m[1]);
          return (
            <g key={j.numero}>
              <circle cx={cx} cy={cy} r="9" fill={COR_METADE[j.metade]} stroke="var(--surface)" strokeWidth="2" />
              <text x={cx} y={cy + 4} textAnchor="middle" className={s.numero}>{j.numero}</text>
            </g>
          );
        })}
        {bola && (() => {
          const [cx, cy] = ponto(bola[0], bola[1]);
          return (
            <g>
              <circle cx={cx} cy={cy} r="5" fill="#fff" stroke="var(--fg)" strokeWidth="1.5" />
              <text x={cx + 8} y={cy - 6} className={s.altura}>{bola[2].toFixed(1).replace(".", ",")} m</text>
            </g>
          );
        })()}
      </svg>
    </section>
  );
}

function Lance({ d, ponto, larg }: { d: Decisao; ponto: (x: number, y: number) => number[]; larg: number }) {
  const [x, y] = d.position_m ?? [d.lado === "A" ? 4.5 : 13.5, larg + d.distancia_cm / 100];
  const [cx, cy] = ponto(x, y);
  const raio = Math.max((d.banda_cm / 100) * M, 4);
  const cor = `var(--${d.veredito})`;
  return (
    <>
      <circle cx={cx} cy={cy} r={raio} fill={cor} fillOpacity=".25" stroke={cor} strokeWidth="1.5" strokeDasharray="3 2" />
      <circle cx={cx} cy={cy} r="4" fill={cor} />
    </>
  );
}
