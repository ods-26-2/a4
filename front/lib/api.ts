// contrato da api do a4 -- docs/como-usar.md, secao "Contrato"
export const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

// um toque do rally na areia: o jogador (P1-P4), a metade dele e o tipo
export type TipoToque = "saque" | "recepcao" | "defesa" | "levantamento" | "ataque" | "bloqueio";
export interface Toque {
  numero: number;
  metade: Lado;
  tipo: TipoToque;
  track_id: string | null;
  antes_s: number; // quanto antes da queda
}

export type Veredito = "dentro" | "fora" | "duvida" | "ponto"; // ponto: marcado a mao pelo arbitro
export type Lado = "A" | "B";

export interface Decisao {
  decisao_id: string;
  veredito: Veredito;
  distancia_cm: number; // positivo e fora
  banda_cm: number; // incerteza, 2 sigma
  lado: Lado | null; // a metade da quadra onde a bola quicou (A: antes da rede); null no ponto marcado a mao
  ponto_para?: Lado; // o ponto marcado a mao pelo arbitro: o time
  time_na_metade?: Lado; // o time que estava nessa metade no lance
  position_m: [number, number] | null; // ponto do quique na quadra, x 0-18 m e y 0-9 m; null no mock
  track_id: string | null;
  source_id: string;
  artifact_version: string | null; // versao da calibracao que decidiu (null no ponto marcado a mao)
  zones_version?: string | null; // versao da zona; null quando valeu a medida oficial
  clip?: ClipeS4; // replay do lance pelo S4 (ods.s4.clip), quando ja chegou
  point_px?: [number, number]; // onde o A4 calculou o quique, no quadro da camera
  video_s?: number; // posicao do lance no video da camera, gravada quando foi decidido
  veredito_imagem?: Veredito; // o que o quique na imagem diz, quando o lance saiu em duvida so por ele
  motivo?: string; // por que o lance pede o arbitro, quando nao e a margem de erro
  toques?: Toque[]; // areia: os toques do rally ate a queda, em ordem
  ultimo_toque?: Toque | null; // quem tocou por ultimo: na bola fora, perde esse time
  origem: "automatica" | "corrigida" | "manual";
  operador: string | null;
  veredito_automatico: Veredito | null;
  anulada: boolean;
  instante: string;
}

export type Modalidade = "quadra" | "areia";

export interface Regra {
  sets_para_vencer: number; // 3 na quadra (melhor de 5), 2 na areia (melhor de 3)
  pontos_set: number;
  pontos_desempate: number; // o ultimo set possivel
}

export interface Partida {
  id: string;
  time_a: string;
  time_b: string;
  source_id: string;
  modalidade: Modalidade;
  saque_inicial: Lado; // quem saca no 1o set; os sets seguintes alternam
  encerrada: boolean;
  decisoes: Decisao[];
  regra: Regra;
  campeonato?: { id: string; nome: string; jogo: string }; // so nas partidas de campeonato
  jogadores_times?: Record<Lado, string[]>; // os jogadores da equipe cadastrada com o nome do time, ou []
  placar: {
    sets: Record<Lado, number>;
    pontos: Record<Lado, number>;
    parciais: Record<Lado, number>[]; // placar de cada set fechado
    saque: Lado | null; // null com a partida decidida
    vencedor: Lado | null;
    na_metade_a: Lado; // o time que esta na metade A agora (os times trocam de quadra)
    troca: boolean; // o ultimo ponto mandou trocar de quadra
  };
}

// token do arbitro: o back exige nas rotas que alteram o jogo quando tem A4_TOKEN. fica no
// navegador; armazenamento bloqueado (aba anonima, previa) so faz pedir de novo
const CHAVE_TOKEN = "a4-token";

function lerToken(): string | null {
  try {
    return localStorage.getItem(CHAVE_TOKEN);
  } catch {
    return null;
  }
}

function guardarToken(token: string) {
  try {
    localStorage.setItem(CHAVE_TOKEN, token);
  } catch {
    // sem armazenamento o token vale so para este pedido
  }
}

async function post<T>(caminho: string, corpo?: unknown, token = lerToken()): Promise<T> {
  const r = await fetch(`${API}${caminho}`, {
    method: "POST",
    headers: { "content-type": "application/json", ...(token ? { authorization: `Bearer ${token}` } : {}) },
    body: corpo === undefined ? undefined : JSON.stringify(corpo),
  });
  if (r.status === 401 && typeof window !== "undefined") {
    const digitado = window.prompt("Token do árbitro")?.trim();
    if (digitado && digitado !== token) {
      guardarToken(digitado);
      return post<T>(caminho, corpo, digitado);
    }
  }
  if (!r.ok) throw new Error(`${caminho}: ${r.status} ${await r.text()}`);
  return r.json();
}

export interface NovaPartida {
  time_a: string;
  time_b: string;
  source_id: string;
  modalidade: Modalidade;
  saque_inicial: Lado;
}

export const criarPartida = (n: NovaPartida) => post<Partida>("/partidas", n);

// a partida na lista da pagina inicial: so o resumo, sem os lances
export interface ResumoPartida {
  id: string;
  time_a: string;
  time_b: string;
  modalidade: Modalidade;
  source_id: string;
  encerrada: boolean;
  criada_em: string | null; // partidas antigas nao tem
  campeonato?: { id: string; nome: string; jogo: string } | null;
  lances: number;
  placar: { sets: Record<Lado, number>; pontos: Record<Lado, number>; vencedor: Lado | null };
}

export const listarPartidas = () => get<ResumoPartida[]>("/partidas");

export interface Equipe {
  id: string;
  nome: string;
  jogadores: [string, string];
  criada_em: string;
}

export const listarEquipes = () => get<Equipe[]>("/equipes");
export const criarEquipe = (e: { nome: string; jogadores: [string, string] }) => post<Equipe>("/equipes", e);
export const removerEquipe = (id: string) => post<{ removida: string }>(`/equipes/${encodeURIComponent(id)}/remover`);

// campeonato todos contra todos; o back guarda em campeonatos.json e calcula o ranking (FIVB)
export type SituacaoJogo = "a_jogar" | "ao_vivo" | "concluido" | "interrompido";

export interface Jogo {
  id: string;
  rodada: number;
  time_a: string;
  time_b: string;
  partida_id: string | null;
  situacao: SituacaoJogo;
  resultado: { vencedor: Lado; sets: Record<Lado, number>; parciais: Record<Lado, number>[] } | null;
}

export interface LinhaRanking {
  posicao: number;
  time: string;
  jogos: number;
  vitorias: number;
  derrotas: number;
  pontos: number;
  sets_pro: number;
  sets_contra: number;
  pontos_pro: number;
  pontos_contra: number;
}

export interface Campeonato {
  id: string;
  nome: string;
  modalidade: Modalidade;
  times: string[];
  criado_em: string;
  regra: Regra;
  jogos: Jogo[];
  ranking: LinhaRanking[];
}

async function get<T>(caminho: string): Promise<T> {
  const r = await fetch(`${API}${caminho}`, { cache: "no-store" });
  if (!r.ok) throw new Error(`${caminho}: ${r.status} ${await r.text()}`);
  return r.json();
}

export const listarCampeonatos = () => get<Campeonato[]>("/campeonatos");
export const lerCampeonato = (id: string) => get<Campeonato>(`/campeonatos/${id}`);
export const criarCampeonato = (c: { nome: string; modalidade: Modalidade; times: string[] }) =>
  post<Campeonato>("/campeonatos", c);
export const iniciarJogo = (campeonato: string, jogo: string, c: { source_id: string; saque_inicial: Lado }) =>
  post<Partida>(`/campeonatos/${campeonato}/jogos/${jogo}/iniciar`, c);
export const encerrarPartida = (id: string) => post<Partida>(`/partidas/${id}/encerrar`);

// 6c: o replay da jogada e um clipe do S4; o back pede (ods.s4.capture.command) e o clipe
// chega no proprio lance. url e null quando o back nao sabe abrir o media_uri do S4
export interface ClipeS4 {
  clip_id: string;
  media_uri: string;
  url: string | null;
  start_at: string;
  end_at: string;
  expires_at: string;
}

export const pedirReplay = (id: string) => post<{ pedido: string }>(`/decisoes/${id}/replay`);

// pseudo-P6: a gravacao servida pelo back no lugar do P6 e dos clipes do S4
export const VIDEO_P6 = `${API}/p6/video`;

// com o barramento ligado, a sessao de replay da camera: o player toca no mesmo ponto
export interface SessaoP6 {
  session_id: string;
  started_at: string; // origem do captured_at: lance em started_at + t esta em t no video
  publicada_em: string; // quando a volta atual comecou no relogio
}

// video muda quando o back troca de gravacao: entra na url do player para ele recarregar
export interface EstadoP6 {
  video: string | null;
  sessao: SessaoP6 | null;
}

// bolas do S1 no tempo do video (s), para desenhar por cima do player; em_jogo = a que o A4
// pos no voo da bola, as outras sao o que o detector achou e o filtro fisico descartou
// jogador numerado pelo A4 (jogadores.py): 1 e 2 na metade A, 3 e 4 na B; px e o pe, m o pe na quadra
export interface JogadorP6 {
  numero: number;
  metade: Lado;
  track_id: string;
  px: [number, number];
  m: [number, number];
  bbox: [number, number, number, number] | null;
}

export interface DeteccaoP6 {
  t: number;
  bolas: [number, number, boolean][];
  jogadores?: JogadorP6[];
  bola_m?: [number, number, number] | null; // ponto do voo 3D em curso: x, y no chao e z de altura
  toque?: { numero: number; metade: Lado; tipo: TipoToque; px: [number, number] } | null; // toque da areia neste quadro
}

// o chao segundo a calibracao do I3, em pixels da camera: a quadra oficial, a rede e uma grade de 1 m
export interface MalhaP6 {
  largura: number | null;
  altura: number | null;
  versao: string;
  quadra: [number, number][] | null;
  rede: [number, number][] | null;
  grade: [number, number][][];
}

export const malhaP6 = async (sourceId: string, modalidade: Modalidade): Promise<MalhaP6 | null> => {
  const r = await fetch(`${API}/p6/malha?source_id=${encodeURIComponent(sourceId)}&modalidade=${modalidade}`, { cache: "no-store" });
  return r.ok ? r.json() : null;
};

export const deteccoesP6 = async (de: number, ate: number): Promise<DeteccaoP6[]> => {
  const r = await fetch(`${API}/p6/deteccoes?de=${de}&ate=${ate}`, { cache: "no-store" });
  return r.ok ? r.json() : [];
};

export const estadoP6 = async (): Promise<EstadoP6> => {
  const r = await fetch(`${API}/p6`, { cache: "no-store" });
  if (!r.ok) throw new Error(`/p6: ${r.status}`);
  return r.json();
};


// pan e tilt vao na query, como o back espera
export interface EstadoCamera {
  conectado: boolean;
  disponivel: boolean;
  estado_recebido?: boolean;
  pan_deg: number;
  tilt_deg: number;
  atualizado_em: string | null;
  topico: string;
  mensagem: string;
}

export const estadoCamera = async (): Promise<EstadoCamera> => {
  const r = await fetch(`${API}/camera/estado`, { cache: "no-store" });
  if (!r.ok) throw new Error(`/camera/estado: ${r.status} ${await r.text()}`);
  return r.json();
};

export const enquadrar = (pan_deg: number, tilt_deg: number) =>
  post<{ status: string; command_id?: string; pan_deg: number; tilt_deg: number; topico?: string; aviso?: string }>(
    `/camera/enquadrar?pan_deg=${encodeURIComponent(pan_deg)}&tilt_deg=${encodeURIComponent(tilt_deg)}`,
  );

// zona da quadra: o front manda o desenho (0 a 1) e o back devolve o artefato em metros
export interface Zona {
  artifact_version: string;
  poligono_m: [number, number][];
  erro_cm: number;
  aviso?: string;
}

export interface VersaoZona {
  artifact_version: string;
  valid_from: string;
  poligono_m: [number, number][];
  erro_cm: number;
}

export interface EstadoZona {
  calibracao: string | null; // versao da calibracao do i3; sem ela nao da para converter
  zona: Zona | null; // a que vale: a versao mais nova
  versoes: VersaoZona[]; // da mais nova para a mais velha
}

export const lerZona = async (source_id: string): Promise<EstadoZona> => {
  const r = await fetch(`${API}/zonas/${encodeURIComponent(source_id)}`, { cache: "no-store" });
  if (!r.ok) throw new Error(`/zonas: ${r.status} ${await r.text()}`);
  return r.json();
};

// voltar uma zona antiga cria uma versao nova com o mesmo desenho
export const usarZona = (source_id: string, versao: string) =>
  post<Zona>(`/zonas/${encodeURIComponent(source_id)}/${encodeURIComponent(versao)}/usar`);

export const salvarZona = (corpo: { source_id: string; largura: number; altura: number; pontos: { x: number; y: number }[] }) =>
  post<Zona>("/zonas", corpo);

export const corrigir = (id: string, veredito: Veredito, operador: string) =>
  post<Decisao>(`/decisoes/${id}/correcao`, { veredito, operador });

export const desfazer = (id: string) => post<Partida>(`/pontos/${id}/desfazer`);

// o arbitro marca o ponto do rally que o sistema nao decidiu (ninguem viu a queda)
export const marcarPonto = (partida: string, time: Lado, operador: string) =>
  post<Partida>(`/partidas/${encodeURIComponent(partida)}/ponto`, { time, operador });

// o arbitro troca os times de metade a partir do proximo lance (sorteio do set, troca que passou da hora)
export const inverterLados = (partida: string, operador: string) =>
  post<Partida>(`/partidas/${encodeURIComponent(partida)}/inverter-lados`, { operador });

// o back manda a partida inteira a cada mudanca; devolve a funcao que fecha a conexao
export function ouvirPartida(id: string, aoMudar: (p: Partida) => void, aoCair: () => void) {
  const fonte = new EventSource(`${API}/eventos?partida=${encodeURIComponent(id)}`);
  fonte.addEventListener("partida", (e) => aoMudar(JSON.parse((e as MessageEvent).data)));
  fonte.onerror = aoCair;
  return () => fonte.close();
}
