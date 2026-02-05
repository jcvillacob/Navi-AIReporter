module.exports = {
  content: ["./index.html", "./src/**/*.{js,jsx,ts,tsx}"],
  theme: {
    extend: {
      colors: {
        midnight: "#0b0e14",
        steel: "#131a26",
        neon: "#7cf3a0",
        sun: "#ffb703",
        alert: "#ff5d5d"
      },
      boxShadow: {
        glow: "0 0 40px rgba(124, 243, 160, 0.18)"
      }
    }
  },
  darkMode: "class",
  plugins: []
};
