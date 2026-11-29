import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, readFile, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { validateTopology, loadTopology, updateTopology } from './topology.mjs';
import { startServer } from './server.mjs';

const fixture = JSON.parse(await readFile(new URL('../../../topology.json', import.meta.url), 'utf8'));
const copy = () => structuredClone(fixture);
const update = data => ({ expectedRevision: data.revision, lab: data.lab, devices: data.devices, links: data.links });

test('rejects a narrower or broader subnet overlapping the Tailscale route', () => {
    for (const cidr of ['192.168.50.0/25', '192.168.0.0/16']) {
        const data = copy();
        data.lab.subnet = cidr;
        assert.throws(() => validateTopology(data), /overlaps/);
    }
});

test('rejects invalid, broadcast and duplicate host addresses', () => {
    for (const host of ['192.168.1.255', '192.168.2.2', fixture.lab.gateway, '192.168.1.999']) {
        const data = copy();
        data.lab.host = host;
        assert.throws(() => validateTopology(data));
    }
});

test('rejects unknown formats and broken connection identities', () => {
    const data = copy();
    data.version = 2;
    assert.throws(() => validateTopology(data), /format/);
    data.version = 1;
    data.links[0].to = 'missing';
    assert.throws(() => validateTopology(data), /known devices/);
});

test('permits an unconfirmed AP without guessing its IP, rejects unusable confirmed addresses', () => {
    const unconfirmed = copy();
    unconfirmed.lab.ap = null;
    validateTopology(unconfirmed);
    for (const address of ['192.168.1.255', fixture.lab.host, '192.168.2.1']) {
        const data = copy();
        data.lab.ap = address;
        assert.throws(() => validateTopology(data), /AP must/);
    }
});

test('persists edits atomically, preserves exclusions and rejects stale writes', async () => {
    const directory = await mkdtemp(join(tmpdir(), 'wpa2-topology-test-'));
    const path = join(directory, 'topology.json');
    try {
        await writeFile(path, JSON.stringify(fixture));
        const changes = update(copy());
        changes.lab.ssid = 'Edited-Lab';
        const saved = await updateTopology(path, changes);
        assert.equal(saved.revision, fixture.revision + 1);
        assert.equal((await loadTopology(path)).lab.ssid, 'Edited-Lab');
        assert.deepEqual(saved.excludedSubnets, fixture.excludedSubnets);
        await assert.rejects(updateTopology(path, changes), /reload before saving/);
        await writeFile(path, '{"format":"broken"}');
        await assert.rejects(updateTopology(path, changes));
        assert.equal(await readFile(path, 'utf8'), '{"format":"broken"}');
    } finally {
        await rm(directory, { recursive: true });
    }
});

test('HTTP API exposes saved state and rejects cross-origin or invalid edits', async () => {
    const directory = await mkdtemp(join(tmpdir(), 'wpa2-http-test-'));
    const path = join(directory, 'topology.json');
    let server;
    try {
        await writeFile(path, JSON.stringify(fixture));
        server = await startServer(path, () => {});
        assert.equal((await fetch(server.url)).status, 200);
        const endpoint = new URL('/api/topology', server.url);
        assert.deepEqual(await (await fetch(endpoint)).json(), fixture);
        const forbidden = await fetch(endpoint, { method: 'POST', headers: { Origin: 'https://example.invalid', 'Content-Type': 'application/json' }, body: JSON.stringify(update(copy())) });
        assert.equal(forbidden.status, 403);
        const invalid = await fetch(endpoint, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
        assert.equal(invalid.status, 400);
        const saved = await fetch(endpoint, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(update(copy())) });
        assert.equal(saved.status, 200);
        assert.equal((await saved.json()).revision, fixture.revision + 1);
        await writeFile(path, '{"format":"invalid"}');
        const broken = await fetch(endpoint);
        assert.notEqual(broken.status, 200);
        assert.match((await broken.json()).error, /Topology/);
    } finally {
        if (server) await server.close();
        await rm(directory, { recursive: true });
    }
});
