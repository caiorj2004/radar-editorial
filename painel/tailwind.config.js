// Gera site/lib/estilo.css. Rode depois de mudar classes em site/index.html:
// npx tailwindcss@3.4.17 -c painel/tailwind.config.js -i painel/estilo.css -o site/lib/estilo.css --minify
module.exports = {
  content: [__dirname + '/../site/index.html'],
  darkMode: 'class',
  theme: {
    extend: {
      fontFamily: {
        sans: ['Inter', 'ui-sans-serif', 'system-ui', '-apple-system', 'BlinkMacSystemFont', 'Segoe UI', 'Roboto', 'sans-serif'],
      },
    },
  },
};
