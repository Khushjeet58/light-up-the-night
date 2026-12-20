import { mkdir, copyFile, writeFile } from "node:fs/promises";

const required = ["COGNITO_USER_POOL_ID", "COGNITO_USER_POOL_CLIENT_ID", "COGNITO_DOMAIN"];
const config = {
  cognito: {
    userPoolId: process.env.COGNITO_USER_POOL_ID || "ap-south-1_hQjT4E4CM",
    userPoolClientId: process.env.COGNITO_USER_POOL_CLIENT_ID || "34q6kut43b4mvditkoiuc4cuat",
    domain: process.env.COGNITO_DOMAIN || "light-up-night-044256531400-ap-south-1.auth.ap-south-1.amazoncognito.com",
  },
  apiUrl: (process.env.API_URL || "https://2ubg39369j.execute-api.ap-south-1.amazonaws.com").replace(/\/$/, ""),
  publicDemo: true,
};

await mkdir("dist", { recursive: true });
await Promise.all([
  copyFile("index.html", "dist/index.html"),
  copyFile("auth.js", "dist/auth.js"),
  copyFile("dev-auth.js", "dist/dev-auth.js"),
  copyFile("state.json", "dist/state.json"),
]);
await writeFile(
  "dist/runtime-config.js",
  "window.LIGHT_UP_CONFIG = " + JSON.stringify(config) + ";\n",
  "utf8",
);
const missing = required.filter(name => !config.cognito[({ COGNITO_USER_POOL_ID: "userPoolId", COGNITO_USER_POOL_CLIENT_ID: "userPoolClientId", COGNITO_DOMAIN: "domain" })[name]]);
if (missing.length) {
  console.warn("Cognito is not configured. Set these Amplify environment variables before enabling production sign-in: " + missing.join(", "));
}
console.log("Built static frontend with runtime configuration.");
