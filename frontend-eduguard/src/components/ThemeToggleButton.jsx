import React, { useState, useEffect } from "react";
import { Moon, Sun } from "lucide-react";

const THEME_KEY = "ingeeduca_theme";

export function obtenerTemaGuardado() {
  try {
    return localStorage.getItem(THEME_KEY) === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
}

export function aplicarTemaGlobal(tema) {
  const esOscuro = tema === "dark";
  if (typeof document !== "undefined") {
    document.documentElement.classList.toggle("dark", esOscuro);
    document.documentElement.style.colorScheme = esOscuro ? "dark" : "light";
  }
  try {
    localStorage.setItem(THEME_KEY, esOscuro ? "dark" : "light");
  } catch {
    // ignorar si localStorage no está disponible
  }
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent("ingeeduca-theme-change", { detail: { tema: esOscuro ? "dark" : "light" } }));
  }
}

export default function ThemeToggleButton({ compact = false, className = "" }) {
  const [tema, setTema] = useState(() => obtenerTemaGuardado());

  useEffect(() => {
    aplicarTemaGlobal(tema);
  }, []);

  useEffect(() => {
    const onThemeChange = (e) => {
      if (e?.detail?.tema) {
        setTema(e.detail.tema);
      }
    };
    window.addEventListener("ingeeduca-theme-change", onThemeChange);
    return () => window.removeEventListener("ingeeduca-theme-change", onThemeChange);
  }, []);

  const esOscuro = tema === "dark";

  const toggleTema = () => {
    const siguiente = esOscuro ? "light" : "dark";
    setTema(siguiente);
    aplicarTemaGlobal(siguiente);
  };

  return (
    <button
      type="button"
      onClick={toggleTema}
      title={esOscuro ? "Cambiar a tema claro" : "Cambiar a tema oscuro"}
      aria-label={esOscuro ? "Cambiar a tema claro" : "Cambiar a tema oscuro"}
      className={`theme-toggle-btn inline-flex items-center justify-center gap-1.5 rounded-xl border font-bold text-xs transition-all cursor-pointer active:scale-95 shrink-0 ${
        compact ? "p-1.5 sm:px-2.5 sm:py-1.5" : "px-2.5 py-2 sm:px-3"
      } ${
        esOscuro
          ? "bg-slate-800 border-slate-700 text-amber-300 hover:bg-slate-700 hover:text-amber-200 shadow-xs"
          : "bg-slate-100 border-slate-200 text-slate-700 hover:bg-slate-200 hover:text-slate-900 shadow-2xs"
      } ${className}`}
    >
      {esOscuro ? <Sun size={15} className="text-amber-300" /> : <Moon size={15} className="text-indigo-600" />}
      {!compact && (
        <span className="hidden sm:inline text-[11px]">
          {esOscuro ? "Claro" : "Oscuro"}
        </span>
      )}
    </button>
  );
}
