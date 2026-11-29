import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { loadTopology, updateTopology, TopologyError } from './topology.mjs';

const assets = new Map([
    ['/', ['index.html', 'text/html; charset=utf-8']],
    ['/app.mjs', ['app.mjs', 'text/javascript; charset=utf-8']],
    ['/style.css', ['style.css', 'text/css; charset=utf-8']],
]);

export async function startServer(path, log) {
    const server = createServer(async (request, response) => {
        response.setHeader('Cache-Control', 'no-store');
        response.setHeader('X-Content-Type-Options', 'nosniff');
        response.setHeader('Content-Security-Policy', "default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'");
        try {
            const origin = `http://127.0.0.1:${server.address().port}`;
            if (request.headers.host !== `127.0.0.1:${server.address().port}` || (request.headers.origin && request.headers.origin !== origin)) {
                response.writeHead(403).end('Same-origin requests only');
                return;
            }
            if (request.method === 'GET' && assets.has(request.url)) {
                const [file, type] = assets.get(request.url);
                const content = await readFile(new URL(file, import.meta.url));
                response.writeHead(200, { 'Content-Type': type }).end(content);
                return;
            }
            if (request.url === '/api/topology' && request.method === 'GET') {
                const data = await loadTopology(path);
                response.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify(data));
                return;
            }
            if (request.url === '/api/topology' && request.method === 'POST') {
                if (request.headers['content-type'] !== 'application/json') throw new TopologyError('invalid_topology', 'Use application/json');
                let size = 0;
                const chunks = [];
                for await (const chunk of request) {
                    size += chunk.length;
                    if (size > 65536) throw new TopologyError('invalid_topology', 'Request is too large');
                    chunks.push(chunk);
                }
                let input;
                try {
                    input = JSON.parse(Buffer.concat(chunks).toString('utf8'));
                } catch (error) {
                    if (error instanceof SyntaxError) throw new TopologyError('invalid_topology', 'Invalid JSON');
                    throw error;
                }
                const result = await updateTopology(path, input);
                response.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify(result));
                return;
            }
            response.writeHead(404).end('Not found');
        } catch (error) {
            log(`Network canvas request failed: ${error.message}`);
            const status = error instanceof TopologyError ? (['conflict', 'busy'].includes(error.code) ? 409 : 400) : 500;
            if (!response.headersSent) response.writeHead(status, { 'Content-Type': 'application/json' });
            response.end(JSON.stringify({ error: error.message }));
        }
    });
    await new Promise((resolve, reject) => {
        server.once('error', reject);
        server.listen(0, '127.0.0.1', resolve);
    });
    return { url: `http://127.0.0.1:${server.address().port}/`, close: () => new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve())) };
}
