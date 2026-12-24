import React, { createContext, useContext, useEffect, useState } from 'react';

export type ThemePref = 'light' | 'dark' | 'system';

interface ThemeContextValue {
  theme: ThemePref;
  resolvedTheme: 'light' | 'dark';
  setTheme: (theme: ThemePref) => void;
  reducedTransparency: boolean;
  setReducedTransparency: (val: boolean) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [theme, setThemeState] = useState<ThemePref>(() => {
    return (localStorage.getItem('zop_theme') as ThemePref) || 'system';
  });
  const [reducedTransparency, setReducedTransparencyState] = useState<boolean>(() => {
    return localStorage.getItem('zop_reduced_transparency') === 'true';
  });
  const [systemDark, setSystemDark] = useState<boolean>(() =>
    typeof window !== 'undefined' ? window.matchMedia('(prefers-color-scheme: dark)').matches : false,
  );

  useEffect(() => {
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const handler = (e: MediaQueryListEvent) => setSystemDark(e.matches);
    mq.addEventListener('change', handler);
    return () => mq.removeEventListener('change', handler);
  }, []);

  const resolvedTheme: 'light' | 'dark' = theme === 'system' ? (systemDark ? 'dark' : 'light') : theme;

  useEffect(() => {
    document.documentElement.dataset.theme = resolvedTheme;
    document.documentElement.style.colorScheme = resolvedTheme;
    localStorage.setItem('zop_theme', theme);
  }, [theme, resolvedTheme]);

  useEffect(() => {
    if (reducedTransparency) {
      document.documentElement.dataset.transparency = 'reduced';
    } else {
      delete document.documentElement.dataset.transparency;
    }
    localStorage.setItem('zop_reduced_transparency', String(reducedTransparency));
  }, [reducedTransparency]);

  return (
    <ThemeContext.Provider
      value={{
        theme,
        resolvedTheme,
        setTheme: setThemeState,
        reducedTransparency,
        setReducedTransparency: setReducedTransparencyState,
      }}
    >
      {children}
    </ThemeContext.Provider>
  );
}

export function useTheme() {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error('useTheme must be used inside ThemeProvider');
  return ctx;
}
