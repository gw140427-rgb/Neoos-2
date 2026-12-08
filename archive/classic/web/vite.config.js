import { defineConfig } from "vite";

export default defineConfig({
  // Vercel uses the domain root; GitHub Pages serves this repository under /neoos/.
  base: process.env.GITHUB_PAGES === "true" ? "/neoos/" : "/",
});
