import http from "node:http";
import { randomUUID, timingSafeEqual } from "node:crypto";
import { WebSocketServer, WebSocket } from "ws";

const PORT = Number(process.env.PORT || 3000);
const MCP_TOKEN = process.env.MCP_TOKEN || "";
const PHONE_TOKEN = process.env.PHONE_TOKEN || "";
if (MCP_TOKEN.length < 32 || PHONE_TOKEN.length < 32) {
  console.error("Set MCP_TOKEN and PHONE_TOKEN to separate random secrets of at least 32 characters.");
  process.exit(1);
}

let phone = null;
const pending = new Map();
const same = (a, b) => {
  if (typeof a !== "string" || typeof b !== "string") return false;
  const aa = Buffer.from(a), bb = Buffer.from(b);
  return aa.length === bb.length && timingSafeEqual(aa, bb);
};
const bearer = (req) => (req.headers.authorization || "").startsWith("Bearer ") ? req.headers.authorization.slice(7) : "";
const tools = [
  {name:"phone_status",description:"Return whether the explicitly connected PhoneBridge device is online.",inputSchema:{type:"object",properties:{},additionalProperties:false}},
  {name:"phone_back",description:"Press Android Back on the connected phone.",inputSchema:{type:"object",properties:{},additionalProperties:false}},
  {name:"phone_home",description:"Press Android Home on the connected phone.",inputSchema:{type:"object",properties:{},additionalProperties:false}},
  {name:"phone_notifications",description:"Open Android's notification shade on the connected phone.",inputSchema:{type:"object",properties:{},additionalProperties:false}},
  {name:"phone_tap",description:"Tap a screen coordinate in pixels on the connected phone. Use only when the user has authorized this control session.",inputSchema:{type:"object",properties:{x:{type:"number",minimum:0},y:{type:"number",minimum:0}},required:["x","y"],additionalProperties:false}},
  {name:"phone_swipe",description:"Swipe between pixel coordinates on the connected phone.",inputSchema:{type:"object",properties:{x1:{type:"number",minimum:0},y1:{type:"number",minimum:0},x2:{type:"number",minimum:0},y2:{type:"number",minimum:0},durationMs:{type:"integer",minimum:1,maximum:2000}},required:["x1","y1","x2","y2"],additionalProperties:false}},
  {name:"phone_type",description:"Enter up to 500 characters into the currently focused text field on the connected phone.",inputSchema:{type:"object",properties:{text:{type:"string",maxLength:500}},required:["text"],additionalProperties:false}}
];

function sendCommand(action, payload = {}) {
  if (!phone || phone.readyState !== WebSocket.OPEN) throw new Error("Phone is offline. Open PhoneBridge and explicitly connect first.");
  const id = randomUUID();
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => { pending.delete(id); reject(new Error("Phone command timed out")); }, 12000);
    pending.set(id, {resolve, reject, timer});
    phone.send(JSON.stringify({type:"command", id, payload:{action, ...payload}}), err => {
      if (err) { clearTimeout(timer); pending.delete(id); reject(new Error("Failed to send command")); }
    });
  });
}
function json(res, status, body) {
  res.writeHead(status, {"content-type":"application/json; charset=utf-8", "cache-control":"no-store"});
  res.end(JSON.stringify(body));
}
const server = http.createServer(async (req, res) => {
  const url = new URL(req.url || "/", "http://localhost");
  if (req.method === "GET" && url.pathname === "/health") return json(res, 200, {ok:true, phoneConnected:!!phone && phone.readyState===WebSocket.OPEN});
  if (url.pathname !== "/mcp" || req.method !== "POST") return json(res, 404, {error:"not_found"});
  if (!same(bearer(req), MCP_TOKEN)) return json(res, 401, {error:"unauthorized"});
  let body = "";
  req.on("data", chunk => { body += chunk; if (body.length > 1024*1024) req.destroy(); });
  req.on("end", async () => {
    let msg;
    try { msg = JSON.parse(body); } catch { return json(res, 400, {error:"invalid_json"}); }
    const id = msg.id ?? null;
    const result = (result) => json(res, 200, {jsonrpc:"2.0", id, result});
    const error = (code, message) => json(res, 200, {jsonrpc:"2.0", id, error:{code,message}});
    if (msg.jsonrpc !== "2.0" || typeof msg.method !== "string") return error(-32600, "Invalid Request");
    if (msg.method === "notifications/initialized" || msg.method.startsWith("notifications/")) { res.writeHead(202); return res.end(); }
    if (msg.method === "initialize") return result({protocolVersion:"2025-03-26",capabilities:{tools:{}},serverInfo:{name:"phonebridge-mcp",version:"0.1.0"}});
    if (msg.method === "ping") return result({});
    if (msg.method === "tools/list") return result({tools});
    if (msg.method !== "tools/call") return error(-32601, "Method not found");
    const name = msg.params?.name, args = msg.params?.arguments || {};
    try {
      if (name === "phone_status") return result({content:[{type:"text",text:phone && phone.readyState===WebSocket.OPEN ? "Phone connected" : "Phone offline"}]});
      const map = {
        phone_back:["back",{}], phone_home:["home",{}], phone_notifications:["notifications",{}],
        phone_tap:["tap",{x:args.x,y:args.y}],
        phone_swipe:["swipe",{x1:args.x1,y1:args.y1,x2:args.x2,y2:args.y2,durationMs:args.durationMs ?? 350}],
        phone_type:["type",{text:args.text}]
      };
      if (!map[name]) return error(-32602, "Unknown tool");
      const [action, payload] = map[name];
      if (name === "phone_tap" && (!Number.isFinite(args.x) || !Number.isFinite(args.y) || args.x < 0 || args.y < 0)) return error(-32602,"Invalid tap coordinates");
      if (name === "phone_swipe" && ![args.x1,args.y1,args.x2,args.y2].every(v=>Number.isFinite(v)&&v>=0)) return error(-32602,"Invalid swipe coordinates");
      if (name === "phone_type" && (typeof args.text !== "string" || args.text.length > 500)) return error(-32602,"Text must be a string of at most 500 characters");
      const answer = await sendCommand(action, payload);
      return result({content:[{type:"text",text:String(answer)}]});
    } catch (e) { return result({isError:true,content:[{type:"text",text:e.message || "Command failed"}]}); }
  });
});

const wss = new WebSocketServer({noServer:true, maxPayload:64*1024});
server.on("upgrade", (req, socket, head) => {
  const url = new URL(req.url || "/", "http://localhost");
  if (url.pathname !== "/phone" || !same(bearer(req), PHONE_TOKEN)) { socket.write("HTTP/1.1 401 Unauthorized\r\nConnection: close\r\n\r\n"); socket.destroy(); return; }
  wss.handleUpgrade(req, socket, head, ws => wss.emit("connection", ws, req));
});
wss.on("connection", ws => {
  if (phone && phone.readyState === WebSocket.OPEN) phone.close(4001, "A new phone session connected");
  phone = ws;
  ws.on("message", data => {
    let msg;
    try { msg = JSON.parse(data.toString()); } catch { return; }
    if (msg.type === "result" && typeof msg.id === "string") {
      const item = pending.get(msg.id);
      if (item) { clearTimeout(item.timer); pending.delete(msg.id); item.resolve(msg.result ?? "ok"); }
    }
  });
  ws.on("close", () => {
    if (phone === ws) phone = null;
    for (const [id, item] of pending) { clearTimeout(item.timer); item.reject(new Error("Phone disconnected")); pending.delete(id); }
  });
});
server.listen(PORT, "0.0.0.0", () => console.log("PhoneBridge gateway listening on", PORT));
