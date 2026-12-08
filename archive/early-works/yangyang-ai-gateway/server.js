import express from "express";
import modelsHandler from "./api/v1/models.js";
import completionsHandler from "./api/v1/chat/completions.js";

const app = express();
const port = Number(process.env.PORT || 3000);

app.use(express.json({ limit: "2mb" }));

app.get("/health", (_req, res) => {
  res.json({ ok: true, service: "yangyang-ai-gateway" });
});

app.all("/api/v1/models", modelsHandler);
app.all("/api/v1/chat/completions", completionsHandler);

app.listen(port, "0.0.0.0", () => {
  console.log(`Yangyang AI Gateway listening on :${port}`);
});
