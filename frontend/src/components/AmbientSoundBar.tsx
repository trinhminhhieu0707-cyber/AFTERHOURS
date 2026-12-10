"use client";

import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

export type SoundPreset = "off" | "rain" | "hearth" | "night";

interface AmbientContextValue {
  preset: SoundPreset;
  volume: number;
  setPreset: (next: SoundPreset) => void;
  setVolume: (next: number) => void;
}

const AmbientContext = createContext<AmbientContextValue | null>(null);

export const SOUND_PRESETS: ReadonlyArray<{ id: SoundPreset; label: string; desc: string }> = [
  { id: "off", label: "Tắt", desc: "Yên lặng" },
  { id: "rain", label: "Mưa đêm", desc: "Tiếng mưa rào dịu ngoài hiên" },
  { id: "hearth", label: "Lửa ấm", desc: "Tiếng củi trầm ấm áp" },
  { id: "night", label: "Đêm tĩnh", desc: "Hòa âm đêm khuya êm nhẹ" },
];

interface ActiveNodes {
  stop: () => void;
  gain: GainNode;
}

function buildNoiseBuffer(ctx: AudioContext, mode: "pink" | "brown"): AudioBuffer {
  const length = ctx.sampleRate * 4;
  const buffer = ctx.createBuffer(1, length, ctx.sampleRate);
  const data = buffer.getChannelData(0);

  if (mode === "brown") {
    let lastOut = 0;
    for (let i = 0; i < length; i++) {
      const white = Math.random() * 2 - 1;
      data[i] = (lastOut + 0.02 * white) / 1.02;
      lastOut = data[i];
      data[i] *= 2.8;
    }
  } else {
    let b0 = 0, b1 = 0, b2 = 0, b3 = 0, b4 = 0, b5 = 0, b6 = 0;
    for (let i = 0; i < length; i++) {
      const white = Math.random() * 2 - 1;
      b0 = 0.99886 * b0 + white * 0.0555179;
      b1 = 0.99332 * b1 + white * 0.0750759;
      b2 = 0.96900 * b2 + white * 0.1538520;
      b3 = 0.86650 * b3 + white * 0.3104856;
      b4 = 0.55000 * b4 + white * 0.5329522;
      b5 = -0.7616 * b5 - white * 0.0168980;
      data[i] = (b0 + b1 + b2 + b3 + b4 + b5 + b6 + white * 0.5362) * 0.08;
      b6 = white * 0.115926;
    }
  }
  return buffer;
}

/**
 * Pure Web Audio API procedural ambient soundscape — ZERO external MP3s or third-party requests.
 * Persists across page transitions inside AppProviders.
 */
export function AmbientSoundProvider({ children }: { children: React.ReactNode }) {
  const [preset, setPresetState] = useState<SoundPreset>("off");
  const [volume, setVolumeState] = useState<number>(0.35);
  const ctxRef = useRef<AudioContext | null>(null);
  const nodesRef = useRef<ActiveNodes | null>(null);

  const teardownCurrent = useCallback(() => {
    if (nodesRef.current) {
      nodesRef.current.stop();
      nodesRef.current = null;
    }
  }, []);

  const startPreset = useCallback(
    (target: SoundPreset, vol: number) => {
      teardownCurrent();
      if (target === "off" || typeof window === "undefined") return;

      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (!AudioCtx) return;

      if (!ctxRef.current) {
        ctxRef.current = new AudioCtx();
      }
      const ctx = ctxRef.current;
      if (ctx.state === "suspended") {
        void ctx.resume();
      }

      const master = ctx.createGain();
      master.gain.setValueAtTime(0.001, ctx.currentTime);
      master.gain.exponentialRampToValueAtTime(Math.max(0.01, vol * 0.45), ctx.currentTime + 0.6);
      master.connect(ctx.destination);

      const stoppables: Array<{ stop: () => void; disconnect: () => void }> = [];

      if (target === "rain") {
        const src = ctx.createBufferSource();
        src.buffer = buildNoiseBuffer(ctx, "pink");
        src.loop = true;

        const lpf = ctx.createBiquadFilter();
        lpf.type = "lowpass";
        lpf.frequency.value = 1150;

        src.connect(lpf);
        lpf.connect(master);
        src.start();
        stoppables.push(src);
      } else if (target === "hearth") {
        const src = ctx.createBufferSource();
        src.buffer = buildNoiseBuffer(ctx, "brown");
        src.loop = true;

        const lpf = ctx.createBiquadFilter();
        lpf.type = "lowpass";
        lpf.frequency.value = 420;

        src.connect(lpf);
        lpf.connect(master);
        src.start();
        stoppables.push(src);
      } else if (target === "night") {
        // Soft warm drone chord (A2 + E3 + C#4 whisper) + gentle night breeze
        const freqs = [110, 164.81, 277.18];
        for (const f of freqs) {
          const osc = ctx.createOscillator();
          osc.type = "sine";
          osc.frequency.value = f;
          const g = ctx.createGain();
          g.gain.value = 0.08;
          osc.connect(g);
          g.connect(master);
          osc.start();
          stoppables.push(osc);
        }
        const breeze = ctx.createBufferSource();
        breeze.buffer = buildNoiseBuffer(ctx, "brown");
        breeze.loop = true;
        const lpf = ctx.createBiquadFilter();
        lpf.type = "lowpass";
        lpf.frequency.value = 260;
        const bg = ctx.createGain();
        bg.gain.value = 0.22;
        breeze.connect(lpf);
        lpf.connect(bg);
        bg.connect(master);
        breeze.start();
        stoppables.push(breeze);
      }

      nodesRef.current = {
        gain: master,
        stop: () => {
          for (const s of stoppables) {
            try {
              s.stop();
              s.disconnect();
            } catch {
              // Ignore already-stopped node
            }
          }
          try {
            master.disconnect();
          } catch {
            // Ignore
          }
        },
      };
    },
    [teardownCurrent]
  );

  const setPreset = useCallback(
    (next: SoundPreset) => {
      setPresetState(next);
      startPreset(next, volume);
    },
    [startPreset, volume]
  );

  const setVolume = useCallback((next: number) => {
    const clamped = Math.min(1, Math.max(0, next));
    setVolumeState(clamped);
    if (nodesRef.current && ctxRef.current) {
      nodesRef.current.gain.gain.setTargetAtTime(
        Math.max(0.005, clamped * 0.45),
        ctxRef.current.currentTime,
        0.08
      );
    }
  }, []);

  useEffect(() => {
    return () => {
      teardownCurrent();
    };
  }, [teardownCurrent]);

  const value = useMemo(
    () => ({ preset, volume, setPreset, setVolume }),
    [preset, volume, setPreset, setVolume]
  );

  return <AmbientContext.Provider value={value}>{children}</AmbientContext.Provider>;
}

export function useAmbientSound(): AmbientContextValue {
  const ctx = useContext(AmbientContext);
  if (!ctx) throw new Error("useAmbientSound must be used inside AmbientSoundProvider");
  return ctx;
}

export function AmbientSoundControl() {
  const { preset, volume, setPreset, setVolume } = useAmbientSound();
  const [open, setOpen] = useState(false);

  const activeObj = SOUND_PRESETS.find((p) => p.id === preset) ?? SOUND_PRESETS[0];

  return (
    <div className="relative">
      <button
        type="button"
        aria-expanded={open}
        aria-label="Không gian âm thanh nền"
        onClick={() => setOpen((prev) => !prev)}
        className={`inline-flex min-h-9 items-center gap-1.5 rounded-full border px-3 py-1 text-xs transition-colors ${
          preset !== "off"
            ? "border-[var(--accent-amber)]/60 bg-[var(--accent-amber)]/14 text-[var(--accent-amber)]"
            : "border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
        }`}
      >
        <span aria-hidden="true">♫</span>
        <span>{preset === "off" ? "Âm thanh" : activeObj.label}</span>
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="Chọn âm thanh nền"
          className="ah-card absolute right-0 z-40 mt-2 w-64 space-y-3 p-4 shadow-2xl"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-[var(--text-primary)]">Không gian âm thanh</span>
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)]"
            >
              Đóng
            </button>
          </div>

          <div className="grid grid-cols-2 gap-1.5">
            {SOUND_PRESETS.map((p) => {
              const active = preset === p.id;
              return (
                <button
                  key={p.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setPreset(p.id)}
                  className={`rounded-xl border px-2.5 py-2 text-left text-xs transition-colors ${
                    active
                      ? "border-[var(--accent-amber)] bg-[var(--accent-amber)]/14 font-medium text-[var(--accent-amber)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <div>{p.label}</div>
                </button>
              );
            })}
          </div>

          {preset !== "off" && (
            <div className="space-y-1 pt-1">
              <div className="flex items-center justify-between text-[0.72rem] text-[var(--text-muted)]">
                <span>Âm lượng</span>
                <span>{Math.round(volume * 100)}%</span>
              </div>
              <input
                type="range"
                min={0.05}
                max={1}
                step={0.05}
                aria-label="Âm lượng âm thanh nền"
                value={volume}
                onChange={(e) => setVolume(Number(e.target.value))}
                className="w-full accent-[var(--accent-amber)]"
              />
            </div>
          )}

          <p className="text-[0.7rem] leading-relaxed text-[var(--text-muted)]">
            Âm thanh được tạo trực tiếp trên trình duyệt của bạn, không tải từ bên thứ ba.
          </p>
        </div>
      )}
    </div>
  );
}

