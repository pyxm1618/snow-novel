import { readFileSync } from "node:fs";
import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

const inventory = "licenses.json";

function packageFile(path: string): string {
  const file = new URL(`./node_modules/${path}`, import.meta.url);
  const text = readFileSync(file, "utf8");
  if (!text.trim()) throw new Error(`Empty package file: ${path}`);
  return text;
}

const notices: Plugin = {
  name: "third-party-notices",
  apply: "build",
  generateBundle: {
    order: "post",
    handler(_, bundle) {
      const file = bundle[inventory];
      if (file?.type !== "asset" || typeof file.source !== "string")
        throw new Error("Missing Vite license inventory");
      const sections: string[] = [];
      for (const { name, version, text } of JSON.parse(file.source)) {
        const id = `${name}@${version}`;
        // This release points to React's root LICENSE. See THIRD-PARTY-NOTICES.md.
        let license = text;
        if (
          !license &&
          id === "react-compiler-runtime@1.0.0" &&
          JSON.parse(packageFile("react/package.json")).version === "19.3.1"
        )
          license = packageFile("react/LICENSE");
        if (!license) throw new Error(`Missing license text for ${id}`);
        sections.push(`## ${id}\n\n${license}`);
      }
      // Also retain notices for re-exports and injected runtime modules.
      for (const path of [
        "@tiptap/pm/LICENSE",
        "@tiptap/pm/THIRD_PARTY_LICENSES.md",
        "vite/LICENSE.md",
        "rolldown/LICENSE",
        "rolldown/THIRD-PARTY-LICENSE",
      ]) {
        sections.push(`## ${path}\n\n${packageFile(path)}`);
      }
      delete bundle[inventory];
      this.emitFile({
        type: "asset",
        fileName: "THIRD-PARTY-NOTICES.txt",
        source: sections.join("\n\n"),
      });
    },
  },
};

export default defineConfig({
  build: { license: { fileName: inventory } },
  plugins: [react(), notices],
  server: {
    proxy: { "/api": process.env.SNOW_API_ORIGIN || "http://127.0.0.1:8000" },
  },
});
