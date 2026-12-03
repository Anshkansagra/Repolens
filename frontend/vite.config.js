import { defineConfig } from "vite";
import { readFileSync } from "node:fs";

const typefaces = {
  "dm-sans": [400, 600, 700],
  "dm-serif-text": [400],
  "ibm-plex-mono": [400],
};

export default defineConfig({
  plugins: [{
    name: "local-typefaces",
    generateBundle() {
      for (const [family, weights] of Object.entries(typefaces)) {
        const root = new URL("./node_modules/@fontsource/" + family + "/", import.meta.url);
        for (const weight of weights) {
          const file = family + "-latin-" + weight + "-normal.woff2";
          this.emitFile({type: "asset", fileName: "fonts/" + file, source: readFileSync(new URL("files/" + file, root))});
        }
        this.emitFile({type: "asset", fileName: "fonts/" + family + "-LICENSE.txt", source: readFileSync(new URL("LICENSE", root))});
      }
    },
  }],
  base: "/workspace-assets/",
  build: {
    outDir: "../static/workspace/dist",
    emptyOutDir: true,
    lib: {
      entry: "src/studio.tsx",
      name: "RepoStudio",
      formats: ["es"],
      fileName: () => "studio.js",
      cssFileName: "studio",
    },
    rollupOptions: { output: { inlineDynamicImports: true } },
  },
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
});
