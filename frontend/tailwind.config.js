// Tailwind CSS 主题变量与动画配置
/** @type {import('tailwindcss').Config} */
export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: [
          "-apple-system",
          "BlinkMacSystemFont",
          "PingFang SC",
          "Hiragino Sans GB",
          "Microsoft YaHei UI",
          "Microsoft YaHei",
          "Segoe UI",
          "sans-serif"
        ],
        mono: [
          "JetBrains Mono",
          "Cascadia Code",
          "Fira Code",
          "Consolas",
          "SFMono-Regular",
          "monospace"
        ]
      },
      colors: {
        nexus: {
          bg: "var(--nx-bg)",
          surface: "var(--nx-surface)",
          card: "var(--nx-card)",
          elevated: "var(--nx-elevated)",
          border: "var(--nx-border)",
          "border-strong": "var(--nx-border-strong)",
          text: "var(--nx-text)",
          secondary: "var(--nx-text-secondary)",
          muted: "var(--nx-text-muted)",
          accent: "var(--nx-accent)",
          "accent-soft": "var(--nx-accent-soft)"
        }
      },
      boxShadow: {
        glow: "0 0 0 1px var(--nx-border), 0 12px 32px -12px rgba(14, 165, 233, 0.22)",
        card: "0 1px 2px rgba(0, 0, 0, 0.06), 0 8px 24px -16px rgba(15, 23, 42, 0.25)"
      }
    }
  },
  plugins: []
};
