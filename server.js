// Servidor de salud HTTP para el despliegue del Service.
// Escucha en el puerto indicado por la variable de entorno PORT,
// en todas las interfaces (0.0.0.0), igual que el health check de bot.py.
const http = require("node:http");

const PORT = Number(process.env.PORT) || 10000;
const HOST = "0.0.0.0";

const server = http.createServer((req, res) => {
  res.writeHead(200, { "Content-Type": "text/plain; charset=utf-8" });
  res.end("Nexus Store Bot OK");
});

server.listen(PORT, HOST, () => {
  console.log(`Servidor de salud HTTP iniciado en ${HOST}:${PORT}`);
});
