import type { Modalidade } from "./api";

// so os textos da tela; quem aplica a regra e o back
export const NOMES_MODALIDADE: Record<Modalidade, string> = {
  quadra: "Vôlei de quadra",
  areia: "Vôlei de areia",
};

export const REGRAS: Record<Modalidade, string> = {
  quadra: "Melhor de 5 · sets a 25 · 5º set a 15",
  areia: "Melhor de 3 · sets a 21 · 3º set a 15",
};

// medida oficial (FIVB), em metros: comprimento x largura. a regra que usa isso e a do back (arbitragem.QUADRAS)
export const MEDIDAS: Record<Modalidade, [number, number]> = {
  quadra: [18, 9],
  areia: [16, 8],
};

// cor de cada metade da quadra no player e no campinho (o canvas nao le variavel de CSS)
export const COR_METADE = { A: "#3fa3ff", B: "#ff9f1c" } as const;
