import { open, readFile, rename, unlink } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';

export class TopologyError extends Error {
    constructor(code, message) {
        super(message);
        this.code = code;
    }
}

function requireValue(condition, message) {
    if (!condition) throw new TopologyError('invalid_topology', message);
}

function shape(value, keys, name) {
    requireValue(value !== null && typeof value === 'object' && !Array.isArray(value), `${name} must be an object`);
    requireValue(Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key)), `${name} has unexpected or missing fields`);
}

function text(value, name, max = 160) {
    requireValue(typeof value === 'string' && value.length > 0 && value.length <= max && !/[\x00-\x1f]/.test(value), `Invalid ${name}`);
}

export function ipv4(value) {
    requireValue(typeof value === 'string' && /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/.test(value), `Invalid IPv4 address: ${value}`);
    const parts = value.split('.').map(Number);
    requireValue(parts.every(part => part <= 255), `Invalid IPv4 address: ${value}`);
    return parts.reduce((result, part) => result * 256 + part, 0);
}

export function subnet(value) {
    requireValue(typeof value === 'string' && /^[^/]+\/\d+$/.test(value), `Invalid IPv4 subnet: ${value}`);
    const [address, length] = value.split('/');
    const prefix = Number(length);
    requireValue(prefix >= 0 && prefix <= 32, `Invalid subnet prefix: ${value}`);
    const start = ipv4(address);
    const size = 2 ** (32 - prefix);
    requireValue(start % size === 0, `Subnet must use its network address: ${value}`);
    return { start, end: start + size - 1, prefix };
}

export function validateTopology(data) {
    shape(data, ['format', 'version', 'revision', 'lab', 'excludedSubnets', 'devices', 'links'], 'Topology');
    requireValue(data.format === 'micropython-wpa2-network' && data.version === 1, 'Unrecognized topology format/version');
    requireValue(Number.isSafeInteger(data.revision) && data.revision >= 0, 'Invalid topology revision');
    shape(data.lab, ['subnet', 'gateway', 'host', 'ap', 'ssid', 'domain', 'radiusPort', 'httpPort'], 'Lab');
    const network = subnet(data.lab.subnet);
    const privateNetworks = ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'].map(subnet);
    requireValue(network.prefix >= 16 && network.prefix <= 29 && privateNetworks.some(range => network.start >= range.start && network.end <= range.end), 'Use a private lab subnet with prefix /16 through /29');
    requireValue(Array.isArray(data.excludedSubnets) && data.excludedSubnets.length > 0, 'Route exclusions are required');
    for (const exclusion of data.excludedSubnets) {
        shape(exclusion, ['cidr', 'reason'], 'Route exclusion');
        text(exclusion.reason, 'exclusion reason');
        const range = subnet(exclusion.cidr);
        requireValue(network.end < range.start || network.start > range.end, `Lab subnet overlaps ${exclusion.cidr}: ${exclusion.reason}`);
    }
    for (const field of ['gateway', 'host']) {
        const address = ipv4(data.lab[field]);
        requireValue(address > network.start && address < network.end, `${field} must be a usable address in the lab subnet`);
    }
    requireValue(data.lab.gateway !== data.lab.host, 'Gateway and host addresses must differ');
    if (data.lab.ap !== null) {
        const address = ipv4(data.lab.ap);
        requireValue(address > network.start && address < network.end && data.lab.ap !== data.lab.host, 'AP must use a distinct usable address in the existing LAN');
    }
    text(data.lab.ssid, 'SSID', 32);
    requireValue(Buffer.byteLength(data.lab.ssid, 'utf8') <= 32, 'SSID must fit in 32 UTF-8 bytes');
    requireValue(typeof data.lab.domain === 'string' && data.lab.domain.length <= 253 && data.lab.domain.split('.').length > 1 && data.lab.domain.split('.').every(label => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i.test(label)), 'Invalid RADIUS server domain');
    for (const field of ['radiusPort', 'httpPort']) {
        requireValue(Number.isInteger(data.lab[field]) && data.lab[field] > 0 && data.lab[field] <= 65535, `Invalid ${field}`);
    }
    requireValue(Array.isArray(data.devices) && data.devices.length > 0 && data.devices.length <= 20, 'Invalid devices');
    const ids = new Set();
    for (const device of data.devices) {
        shape(device, ['id', 'label', 'address', 'status'], 'Device');
        requireValue(typeof device.id === 'string' && /^[a-z][a-z0-9-]*$/.test(device.id) && !ids.has(device.id), 'Invalid or duplicate device id');
        ids.add(device.id);
        text(device.label, 'device label');
        text(device.address, 'device address');
        requireValue(['planned', 'verified', 'blocked'].includes(device.status), 'Invalid verification status');
        if (/^\d+\.\d+\.\d+\.\d+$/.test(device.address)) ipv4(device.address);
    }
    requireValue(ids.size === 7 && ['uplink', 'router', 'host', 'docker', 'android', 'boards', 'wpa3'].every(id => ids.has(id)), 'Use the seven infrastructure device identities');
    requireValue(data.lab.ap === null || data.devices.some(device => device.id === 'router' && device.address === data.lab.ap), 'ASUS address must match the AP management address');
    requireValue(data.devices.some(device => device.id === 'host' && device.address === data.lab.host), 'Host address must match lab host');
    requireValue(Array.isArray(data.links) && data.links.length <= 40, 'Invalid connections');
    const linkIds = new Set();
    for (const link of data.links) {
        shape(link, ['id', 'from', 'to', 'label'], 'Connection');
        requireValue(typeof link.id === 'string' && /^[a-z][a-z0-9-]*$/.test(link.id) && !linkIds.has(link.id), 'Invalid or duplicate connection id');
        linkIds.add(link.id);
        requireValue(ids.has(link.from) && ids.has(link.to) && link.from !== link.to, 'Connection must reference different known devices');
        text(link.label, 'connection label');
    }
    return data;
}

export async function loadTopology(path) {
    return validateTopology(JSON.parse(await readFile(path, 'utf8')));
}

export async function updateTopology(path, input) {
    shape(input, ['expectedRevision', 'lab', 'devices', 'links'], 'Update');
    const lockPath = `${path}.lock`;
    let lock;
    try {
        lock = await open(lockPath, 'wx', 0o600);
    } catch (error) {
        if (error.code === 'EEXIST') throw new TopologyError('busy', 'Another writer holds the topology lock; retry after it finishes');
        throw error;
    }
    const temporary = `${path}.${randomUUID()}.tmp`;
    try {
        const current = await loadTopology(path);
        if (input.expectedRevision !== current.revision) throw new TopologyError('conflict', 'Topology changed; reload before saving');
        const next = validateTopology({ ...current, lab: input.lab, devices: input.devices, links: input.links, revision: current.revision + 1 });
        const file = await open(temporary, 'wx', 0o644);
        try {
            await file.writeFile(`${JSON.stringify(next, null, 2)}\n`);
            await file.sync();
        } finally {
            await file.close();
        }
        await rename(temporary, path);
        return next;
    } finally {
        try {
            try {
                await unlink(temporary);
            } catch (error) {
                if (error.code !== 'ENOENT') throw error;
            }
        } finally {
            await lock.close();
            await unlink(lockPath);
        }
    }
}
