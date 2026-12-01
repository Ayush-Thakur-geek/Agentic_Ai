import {spawnSync} from "node:child_process";
import {fileURLToPath} from "node:url";

const [command, ...args] = process.argv.slice(2);
const root = fileURLToPath(new URL("../", import.meta.url));
const result = spawnSync(command, args, {cwd:root, stdio:"inherit"});
if (result.error) console.error(result.error.message);
process.exit(result.status ?? 1);
