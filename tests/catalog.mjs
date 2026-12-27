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
const replies = (route, type) =>
  messages.filter(
    (message) => message.route_id === route.route_id && message.payload?.type === type,
  );
export const states = (route) => replies(route, "state");
export function afterFilamentRemoval(key) {
  const route = messages.findLast((message) => message.type === "route" && message.key === key);
  return { route, error: replies(route, "errors")[0], recovered: states(route)[0] };
}
