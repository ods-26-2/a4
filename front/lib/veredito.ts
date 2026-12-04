// textos e formatos que mais de um componente usa
import type { TipoToque, Veredito } from "./api";

export const ROTULO: Record<Veredito, string> = {
  dentro: "Dentro",
  fora: "Fora",
  duvida: "Dúvida",
  ponto: "Ponto",
};

export const NOME_TOQUE: Record<TipoToque, string> = {
  saque: "Saque",
  recepcao: "Recepção",
  defesa: "Defesa",
  levantamento: "Levantamento",
  ataque: "Ataque",
  bloqueio: "Bloqueio",
};

// a sigla que o replay mostra na hora do toque, como nas transmissoes: "ATK P3"
export const SIGLA_TOQUE: Record<TipoToque, string> = {
  saque: "SRV",
  recepcao: "REC",
  defesa: "DIG",
  levantamento: "SET",
  ataque: "ATK",
  bloqueio: "BLK",
};

// 21.7 -> "+21,7"; positivo e fora, negativo e dentro
export const formatarCm = (n: number) =>
  (n > 0 ? "+" : "") + n.toFixed(1).replace(".", ",");

export const horario = (iso: string) =>
  new Date(iso).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
