import { readFileSync } from "node:fs";
export const html = readFileSync("build/webview.html", "utf8");
const messages = JSON.parse(readFileSync("build/messages.json", "utf8"));
export const [choices] = messages;
export const routes = messages.filter((message) => message.type === "route");
export const states = (route) =>
  messages.filter(
    (message) => message.route_id === route.route_id && message.payload?.type === "state",
  );
