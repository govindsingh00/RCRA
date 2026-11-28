/** Tailwind CSS v3 config (built with the free standalone CLI, no Node.js needed). */
module.exports = {
  content: ["./analyzer/templates/**/*.html", "./analyzer/static/analyzer/js/**/*.js", "./analyzer/templatetags/**/*.py", "./analyzer/forms.py"],
  theme: {
    extend: {
      colors: { navy: { 950: "#060b1f", 900: "#0b1230", 800: "#111a40", 700: "#1a2557" } },
      fontFamily: { sans: ["Inter", "Segoe UI", "system-ui", "sans-serif"] },
    },
  },
  plugins: [],
};
