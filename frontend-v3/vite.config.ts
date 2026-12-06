import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  base: "/assets/",
  build: {
    outDir: "../gateway/webui",
    emptyOutDir: false,
    assetsDir: "",
    sourcemap: false,
    target: "es2022",
    rollupOptions: {
      output: {
        entryFileNames: "v3-[hash].js",
        chunkFileNames: "v3-[hash].js",
        assetFileNames: "v3-[hash][extname]",
      },
    },
  },
});
