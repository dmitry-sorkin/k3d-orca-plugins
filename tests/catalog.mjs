import { readFileSync } from "node:fs";
export const html = readFileSync("build/webview.html", "utf8");
const { inputs, messages } = JSON.parse(readFileSync("build/messages.json", "utf8"));
export { inputs };
export const choices = messages.find((message) => message.type === "choices");
export const routeFor = (key) =>
  messages.find((message) => message.type === "route" && message.key === key);
export const routes = choices.items
  .filter((item) => !item.hidden)
  .map((item) => routeFor(item.key));
export const states = (route) =>
  messages.filter(
    (message) => message.route_id === route.route_id && message.payload?.type === "state",
  );
