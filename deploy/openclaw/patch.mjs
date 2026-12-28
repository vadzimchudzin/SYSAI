// Closes a hole of the upstream Railway wrapper (arjunkomath/openclaw-railway-template): it added the gateway token to
// every proxied request and redirected any visitor of /openclaw to a link with the token. With the HTTP API enabled
// (SYSAI needs /v1/chat/completions) anybody on the internet would have owned the agent. After the patch a caller
// brings the token itself, and the link with the token is given only behind SETUP_PASSWORD.
// Every replacement must match exactly once: a changed upstream fails the build instead of shipping the hole.
import fs from "node:fs";

const file = process.argv[2] || "src/server.js";
let code = fs.readFileSync(file, "utf8");

function replace(pattern, value) {
  const found = code.match(new RegExp(pattern.source, "g")) || [];
  if (found.length !== 1) throw new Error(`patch: ${pattern} matched ${found.length} times`);
  code = code.replace(pattern, () => value);
}

replace(/  if \(!req\.url\?\.startsWith\("\/hooks\/"\)\) \{\n    proxyReq\.setHeader\("Authorization", `Bearer \$\{OPENCLAW_GATEWAY_TOKEN\}`\);\n  \}\n/, "");
replace(/  proxyReq\.setHeader\("Authorization", `Bearer \$\{OPENCLAW_GATEWAY_TOKEN\}`\);\n/, "");
replace(/    return res\.redirect\(`\/openclaw\?token=\$\{OPENCLAW_GATEWAY_TOKEN\}`\);\n/,
  "    return requireSetupAuth(req, res, () => res.redirect(`/openclaw?token=${OPENCLAW_GATEWAY_TOKEN}`));\n");
if (/setHeader\("Authorization"/.test(code)) throw new Error("patch: the proxy still adds Authorization");

fs.writeFileSync(file, code);
console.log("patched", file);
