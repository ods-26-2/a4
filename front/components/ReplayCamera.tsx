"use client";

import { useEffect, useRef, useState } from "react";
import { VIDEO_P6, deteccoesP6, enquadrar, estadoCamera, estadoP6, malhaP6, pedirReplay, type Decisao, type DeteccaoP6, type MalhaP6, type Partida, type SessaoP6 } from "@/lib/api";
import { COR_METADE } from "@/lib/modalidade";
import { SIGLA_TOQUE } from "@/lib/veredito";
import s from "./ReplayCamera.module.css";

const PASSO_GRAUS = 5;
const ANTES_S = 3; // replay: o lance e os segundos antes dele
const DEPOIS_S = 2;
const MARCAS = 600; // ~2 min de relogio do ao vivo, a 4-5 timeupdate por segundo
// o "ao vivo" roda atras da camera o tempo da analise (I1 -> I2 -> S1 -> A4, ~2 s): assim o quadro
// na tela ja tem as deteccoes e o lance dele, como numa transmissao com analise
const ATRASO_S = 3;

/**
 * Câmera ao vivo, replay do lance e enquadramento P7. Os ângulos exibidos vêm do estado real
 * de ods.p7.state.
 *
 * O vídeo é a gravação que a câmera do jogo toca, servida pelo back, e o replay é um salto
 * nela. Com o barramento, o player segue a sessão da câmera (ods.session.started) e o lance
 * cai em instante - started_at, exato; sem ele, pelo relógio guardado enquanto a tela está
 * aberta.
 */
interface Props {
  lance: Decisao | undefined;
  aviso: (t: string) => void;
  partida: Partida;
  aoCena?: (c: DeteccaoP6 | null) => void; // o quadro na tela (bola e jogadores), para o campinho
}

export default function ReplayCamera({ lance, aviso, partida, aoCena }: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const relogio = useRef<[number, number][]>([]); // [Date.now(), currentTime] do ao vivo
  const aoVivo = useRef(true);
  const sessao = useRef<SessaoP6 | null>(null);
  // ritmo da analise (segundos de video por segundo de relogio): o ao vivo toca nele em vez de saltar.
  // publicada_em = agora - posicao da camera no video, entao anda quando a camera fica atras do relogio
  const ritmo = useRef(1);
  const leitura = useRef<{ t: number; pub: number; id: string } | null>(null);
  const fimReplay = useRef<ReturnType<typeof setTimeout>>(undefined);
  const [modo, setModo] = useState<"ao vivo" | "replay">("ao vivo");
  const [gravacao, setGravacao] = useState<string | null>(null);
  const [falhou, setFalhou] = useState<string | null>(null); // gravacao que o navegador nao abriu
  const [clipe, setClipe] = useState<string | null>(null); // url do clipe do S4 tocando
  const pedidos = useRef(new Set<string>()); // lances ja pedidos ao S4
  const tela = useRef<HTMLCanvasElement>(null);
  const deteccoes = useRef<DeteccaoP6[]>([]);
  const [mostrar, setMostrar] = useState(true);
  const [verMalha, setVerMalha] = useState(true);
  const malha = useRef<MalhaP6 | null>(null); // o chao segundo a calibracao, em pixels da camera
  const avisarCena = useRef(aoCena);
  useEffect(() => { avisarCena.current = aoCena; }, [aoCena]);
  const semVideo = !gravacao || falhou === gravacao;
  const [angulo, setAngulo] = useState({ pan: 0, tilt: 0 });
  const [status, setStatus] = useState("Consultando estado do P7…");
  const [p7Disponivel, setP7Disponivel] = useState(false);
  const [estadoRecebido, setEstadoRecebido] = useState(false);

  useEffect(() => {
    let ativo = true;
    let timer: ReturnType<typeof setTimeout> | undefined;

    async function atualizarEstado() {
      try {
        const p6 = await estadoP6();
        sessao.current = p6.sessao;
        const s = p6.sessao;
        if (s) {
          const agora = Date.now(), pub = Date.parse(s.publicada_em), ant = leitura.current;
          if (ant && ant.id === s.session_id && agora - ant.t > 500) {
            const r = 1 - (pub - ant.pub) / (agora - ant.t);
            ritmo.current = Math.min(1, Math.max(0.1, 0.7 * ritmo.current + 0.3 * r));
          }
          leitura.current = { t: agora, pub, id: s.session_id };
        }
        if (ativo && p6.video) setGravacao(p6.video);
      } catch {
        // back fora do ar: o estado do P7 abaixo avisa
      }
      try {
        const estado = await estadoCamera();
        if (!ativo) return;
        setP7Disponivel(estado.disponivel);
        setEstadoRecebido(Boolean(estado.estado_recebido));
        setStatus(estado.mensagem || (estado.disponivel ? "Kafka conectado" : "P7 indisponível"));
        if (estado.disponivel) setAngulo({ pan: estado.pan_deg, tilt: estado.tilt_deg });
      } catch {
        if (ativo) {
          setP7Disponivel(false);
          setEstadoRecebido(false);
          setStatus("Não foi possível consultar ods.p7.state");
        }
      } finally {
        if (ativo) timer = setTimeout(atualizarEstado, 2000);
      }
    }

    void atualizarEstado();
    return () => {
      ativo = false;
      if (timer) clearTimeout(timer);
      clearTimeout(fimReplay.current);
    };
  }, []);

  useEffect(() => {
    let ativo = true;
    malhaP6(partida.source_id, partida.modalidade).then((m) => { if (ativo) malha.current = m; }).catch(() => {});
    return () => { ativo = false; };
  }, [partida.source_id, partida.modalidade]);

  // sobreposicao: busca bolas e jogadores do S1 em volta do ponto do video e desenha os do quadro atual,
  // por cima da malha do chao
  useEffect(() => {
    if (!(mostrar || verMalha) || clipe) return;
    let ativo = true;
    let quadro = 0;
    let ultimaCena = 0;
    const canvas = tela.current;
    const busca = setInterval(async () => {
      const v = video.current;
      if (v && sessao.current) deteccoes.current = await deteccoesP6(v.currentTime - 1, v.currentTime + 2);
    }, 700);
    const desenhar = () => {
      const v = video.current, c = tela.current;
      if (v && c && ativo) {
        c.width = c.clientWidth;
        c.height = c.clientHeight;
        const g = c.getContext("2d")!;
        g.clearRect(0, 0, c.width, c.height);
        // o video fica inteiro dentro da caixa (object-fit: contain)
        const esc = Math.min(c.width / (v.videoWidth || 1280), c.height / (v.videoHeight || 720));
        const ox = (c.width - (v.videoWidth || 1280) * esc) / 2, oy = (c.height - (v.videoHeight || 720) * esc) / 2;
        const t = v.currentTime;
        const perto = deteccoes.current.reduce<DeteccaoP6 | null>((m, d) => (!m || Math.abs(d.t - t) < Math.abs(m.t - t) ? d : m), null);
        const m = malha.current;
        if (verMalha && m) {
          const linha = (pts: [number, number][], cor: string, largura: number) => {
            g.beginPath();
            pts.forEach(([u, w], i) => (i ? g.lineTo : g.moveTo).call(g, ox + u * esc, oy + w * esc));
            g.strokeStyle = cor;
            g.lineWidth = largura;
            g.stroke();
          };
          for (const l of m.grade) linha(l, "rgba(255,255,255,.45)", 1);
          if (m.quadra) linha(m.quadra, "rgba(255,255,255,.85)", 2);
          if (m.rede) linha(m.rede, "rgba(255,210,63,.9)", 2);
        }
        const agora = Date.now();
        if (agora - ultimaCena > 120) {
          ultimaCena = agora;
          avisarCena.current?.(perto && Math.abs(perto.t - t) < 0.1 ? perto : null);
        }
        if (mostrar && perto && Math.abs(perto.t - t) < 0.04) {
          for (const j of perto.jogadores ?? []) {
            const cor = COR_METADE[j.metade];
            g.strokeStyle = cor;
            g.lineWidth = 2;
            if (j.bbox) g.strokeRect(ox + j.bbox[0] * esc, oy + j.bbox[1] * esc, (j.bbox[2] - j.bbox[0]) * esc, (j.bbox[3] - j.bbox[1]) * esc);
            const [u, w] = j.bbox ? [j.bbox[0], j.bbox[1]] : j.px;
            g.font = "bold 13px sans-serif";
            const texto = `P${j.numero}`;      // so o jogador: a cor ja diz a metade
            g.fillStyle = cor;
            g.fillRect(ox + u * esc, oy + w * esc - 17, g.measureText(texto).width + 8, 17);
            g.fillStyle = "#06141d";
            g.fillText(texto, ox + u * esc + 4, oy + w * esc - 4);
          }
          for (const [u, w, emJogo] of perto.bolas) {
            g.beginPath();
            g.arc(ox + u * esc, oy + w * esc, emJogo ? 9 : 7, 0, 2 * Math.PI);
            g.lineWidth = emJogo ? 3 : 1.5;
            g.strokeStyle = emJogo ? "#22e06b" : "#ffd23f";
            g.stroke();
          }
        }
        // o toque (areia) na hora, junto da bola: "ATK P3" por 1 s a partir do quadro em que aconteceu
        if (mostrar) {
          for (const f of deteccoes.current) {
            if (!f.toque || t - f.t < -0.02 || t - f.t >= 1.0) continue;
            const texto = `${SIGLA_TOQUE[f.toque.tipo]} P${f.toque.numero}`;
            const [u, w] = f.toque.px;
            g.font = "bold 22px sans-serif";
            const larg = g.measureText(texto).width + 14;
            const x = ox + u * esc - larg / 2, y = oy + w * esc - 52;
            g.fillStyle = "rgba(6, 20, 29, 0.85)";
            g.fillRect(x, y, larg, 30);
            g.fillStyle = COR_METADE[f.toque.metade];
            g.fillRect(x, y, 4, 30);
            g.fillStyle = "#ffffff";
            g.fillText(texto, x + 9, y + 23);
          }
        }
        // onde o A4 calculou o quique: a partir do quadro em que a bola toca a areia (video_s e esse instante), nao antes
        const s = sessao.current;
        const tl = lance?.video_s ?? (s && lance ? (Date.parse(lance.instante) - Date.parse(s.started_at)) / 1000 : null);
        if (lance?.point_px && tl !== null) {
          if (t - tl >= -0.02 && t - tl < 0.8) {
            g.beginPath();
            g.arc(ox + lance.point_px[0] * esc, oy + lance.point_px[1] * esc, 16, 0, 2 * Math.PI);
            g.lineWidth = 3;
            g.strokeStyle = "#ff3b3b";
            g.stroke();
          }
        }
      }
      quadro = requestAnimationFrame(desenhar);
    };
    quadro = requestAnimationFrame(desenhar);
    return () => {
      ativo = false;
      clearInterval(busca);
      cancelAnimationFrame(quadro);
      canvas?.getContext("2d")?.clearRect(0, 0, canvas.width, canvas.height);
    };
  }, [mostrar, verMalha, clipe, lance]);

  function marcar() {
    const v = video.current;
    if (!v || !aoVivo.current) return;
    if (Math.abs(v.playbackRate - ritmo.current) > 0.02) v.playbackRate = ritmo.current;
    const s = sessao.current;
    if (s) {
      // o quadro que a camera mandou ao I1 ha ATRASO_S; corrige se escorregar mais de 1 s
      const esperado = (((Date.now() - Date.parse(s.publicada_em)) / 1000 - ATRASO_S) % v.duration + v.duration) % v.duration;
      if (Math.abs(v.currentTime - esperado) > 1) v.currentTime = esperado;
    }
    relogio.current.push([Date.now(), v.currentTime]);
    if (relogio.current.length > MARCAS) relogio.current.shift();
  }

  function replay() {
    const v = video.current;
    if (!lance) return aviso("Ainda não há lance para rever");
    // 6c: o replay e o clipe do S4. se ja chegou, toca ele; senao pede (uma vez) e, ate chegar,
    // salta na gravacao que ja toca
    if (lance.clip?.url) {
      aoVivo.current = false;
      clearTimeout(fimReplay.current);
      setModo("replay");
      return setClipe(lance.clip.url);
    }
    if (!pedidos.current.has(lance.decisao_id)) {
      pedidos.current.add(lance.decisao_id);
      pedirReplay(lance.decisao_id).catch(() => pedidos.current.delete(lance.decisao_id));
    }
    if (!v || semVideo) return aviso("Pseudo-P6 sem vídeo");
    const alvo = Date.parse(lance.instante);
    const marca = relogio.current.findLast(([t]) => t <= alvo);
    const s = sessao.current;
    // a posicao gravada no lance vale mesmo sem a sessao (back reiniciado, partida encerrada)
    if (lance.video_s === undefined && !s && !marca) return aviso("Esse lance é de antes desta tela abrir o vídeo; não há gravação dele");
    const instante = lance.video_s ?? (s ? (alvo - Date.parse(s.started_at)) / 1000 : (marca![1] + (alvo - marca![0]) / 1000) % v.duration);
    if (instante < 0 || instante > v.duration) return aviso("Esse lance não é da gravação que está tocando");
    const volta = { t: Date.now(), pos: v.currentTime };
    aoVivo.current = false;
    setModo("replay");
    v.playbackRate = 1;                                   // o replay do lance e na velocidade do jogo
    v.currentTime = Math.max(0, instante - ANTES_S);
    clearTimeout(fimReplay.current);
    fimReplay.current = setTimeout(() => {
      // volta para onde o ao vivo estaria se não tivesse parado
      v.currentTime = (volta.pos + ritmo.current * (Date.now() - volta.t) / 1000) % v.duration;   // ja com o atraso
      aoVivo.current = true;
      setModo("ao vivo");
    }, (ANTES_S + DEPOIS_S) * 1000);
  }

  async function mover(dPan: number, dTilt: number, centralizar = false) {
    if (!p7Disponivel) return aviso("Câmera P7 indisponível. Verifique A4_KAFKA_ENABLED e a conexão Kafka.");
    const pan = centralizar ? 0 : angulo.pan + dPan;
    const tilt = centralizar ? 0 : angulo.tilt + dTilt;
    try {
      const r = await enquadrar(pan, tilt);
      setStatus(r.aviso ?? `Comando enviado (${r.command_id ?? "sem ID"}); aguardando ods.p7.state`);
      // Não altera os ângulos de forma otimista: só o estado publicado pelo P7 confirma a posição.
    } catch (e) {
      aviso(String(e));
      setStatus("Falha ao enviar comando para o P7");
    }
  }

  return (
    <section className="painel" aria-label="Replay e câmera">
      <h2>Replay e câmera</h2>
      {semVideo ? (
        <div className={s.video}>{gravacao ? "Pseudo-P6 sem vídeo. Confira A4_P6_VIDEO no back." : "Carregando o vídeo…"}</div>
      ) : (
        <div className={s.tela}>
          <video ref={video} src={clipe ?? `${VIDEO_P6}?gravacao=${encodeURIComponent(gravacao)}`} autoPlay muted
            loop={!clipe} playsInline onTimeUpdate={marcar}
            onEnded={() => { if (clipe) { setClipe(null); aoVivo.current = true; setModo("ao vivo"); } }}
            onError={() => { if (clipe) { setClipe(null); aoVivo.current = true; setModo("ao vivo"); aviso("O clipe do S4 não abriu; replay na gravação"); } else setFalhou(gravacao); }} />
          <canvas ref={tela} className={s.sobreposicao} aria-hidden="true" />
          <span className={`${s.selo} ${modo === "replay" ? s.replay : ""}`}>{clipe ? "replay · S4" : modo}</span>
        </div>
      )}
      <div>
        <button className="botao pri" onClick={replay}>Replay do lance</button>
        <label className={s.opcao}>
          <input type="checkbox" checked={mostrar} onChange={(e) => setMostrar(e.target.checked)} /> Mostrar detecções
        </label>
        <label className={s.opcao}>
          <input type="checkbox" checked={verMalha} onChange={(e) => setVerMalha(e.target.checked)} /> Malha do chão
        </label>
      </div>

      <div className={s.camera}>
        <div className={s.pad} role="group" aria-label="Enquadramento da câmera">
          <span />
          <button disabled={!p7Disponivel} onClick={() => mover(0, PASSO_GRAUS)} aria-label="Para cima">▲</button>
          <span />
          <button disabled={!p7Disponivel} onClick={() => mover(-PASSO_GRAUS, 0)} aria-label="Para a esquerda">◀</button>
          <button disabled={!p7Disponivel} onClick={() => mover(0, 0, true)} aria-label="Centralizar">0°</button>
          <button disabled={!p7Disponivel} onClick={() => mover(PASSO_GRAUS, 0)} aria-label="Para a direita">▶</button>
          <span />
          <button disabled={!p7Disponivel} onClick={() => mover(0, -PASSO_GRAUS)} aria-label="Para baixo">▼</button>
          <span />
        </div>
        <div className={s.angulos}>
          <span className="rotulo">P7 · {!p7Disponivel ? "indisponível" : estadoRecebido ? "estado recebido" : "barramento conectado"}</span>
          <span>pan <b>{angulo.pan.toFixed(1)}°</b></span>
          <span>tilt <b>{angulo.tilt.toFixed(1)}°</b></span>
          <span className={s.status}>{status}</span>
          <span className={s.status}>Tópicos: ods.p7.move.command / ods.p7.state</span>
        </div>
      </div>
    </section>
  );
}
