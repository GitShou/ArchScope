// This is the trusted build entry. Inputs never name a module or a script.
import { readFileSync } from "node:fs";
import { cliSnapshot } from "./src/cliSnapshot";
import { renderHtml } from "./src/standalone";

const { script, css, ...data } = JSON.parse(readFileSync(0, "utf8"));
process.stdout.write(renderHtml(cliSnapshot(data), script, css));
