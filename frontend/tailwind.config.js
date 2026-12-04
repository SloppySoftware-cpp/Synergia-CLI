/** @type {import('tailwindcss').Config} */
// Design tokens live in src/index.css as CSS variables (light + dark), so the
// theme switches without rebuilding classes. Names describe roles, not hues.
const token = (name) => `rgb(var(--c-${name}) / <alpha-value>)`;

export default {
  content: ["./index.html", "./src/**/*.{js,jsx}"],
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        canvas: token("canvas"),
        sidebar: token("sidebar"),
        card: token("card"),
        subtle: token("subtle"),
        line: token("line"),
        ink: token("ink"),
        muted: token("muted"),
        accent: { DEFAULT: token("accent"), hover: token("accent-hover"), ink: token("accent-ink") },
        ok: { DEFAULT: token("ok"), ink: token("ok-ink") },
        warn: { DEFAULT: token("warn"), ink: token("warn-ink") },
        crit: { DEFAULT: token("crit"), ink: token("crit-ink") },
      },
      fontFamily: {
        sans: ['"Inter Variable"', "system-ui", "-apple-system", '"Segoe UI"', "Roboto", "sans-serif"],
        serif: ['"Source Serif 4 Variable"', '"Iowan Old Style"', "Georgia", "serif"],
        mono: ["ui-monospace", '"SF Mono"', "Menlo", "Consolas", "monospace"],
      },
      borderRadius: { card: "12px", control: "8px" },
      boxShadow: {
        card: "0 1px 2px rgb(38 37 30 / 0.04), 0 1px 3px rgb(38 37 30 / 0.05)",
        pop: "0 8px 24px rgb(38 37 30 / 0.12), 0 2px 6px rgb(38 37 30 / 0.06)",
      },
      transitionDuration: { DEFAULT: "150ms" },
    },
  },
  plugins: [],
};
