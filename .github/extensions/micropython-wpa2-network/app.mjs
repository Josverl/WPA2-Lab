let current;
const status = document.querySelector('#status');
const form = document.querySelector('#editor');
const positions = {
    uplink: [320, 15], router: [320, 135], host: [35, 260], docker: [35, 390],
    android: [605, 260], boards: [320, 390], wpa3: [605, 510],
};
const fields = {
    subnet: 'Existing LAN subnet (CIDR)', gateway: 'Existing LAN gateway', host: 'Existing host Ethernet IP',
    ap: 'ASUS management IP (leave blank until confirmed)',
    ssid: 'Enterprise SSID', domain: 'RADIUS certificate domain', radiusPort: 'RADIUS UDP port', httpPort: 'Verification HTTP port',
};

function element(tag, text, parent) {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (parent) parent.append(item);
    return item;
}

function input(parent, title, value, name, type = 'text') {
    const label = element('label', title, parent);
    const field = element('input', undefined, label);
    field.type = type;
    field.name = name;
    field.value = value ?? '';
    field.required = true;
    return field;
}

function svgElement(tag, attributes, text, parent) {
    const item = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [name, value] of Object.entries(attributes)) item.setAttribute(name, value);
    if (text !== undefined) item.textContent = text;
    parent.append(item);
    return item;
}

function draw(data) {
    const diagram = document.querySelector('#diagram');
    diagram.replaceChildren();
    for (const link of data.links) {
        const from = positions[link.from], to = positions[link.to];
        if (!from || !to) continue;
        const line = svgElement('line', { x1: from[0] + 120, y1: from[1] + 38, x2: to[0] + 120, y2: to[1] + 38, class: 'edge' }, undefined, diagram);
        svgElement('title', {}, link.label, line);
    }
    for (const device of data.devices) {
        const [x, y] = positions[device.id] || [320, 510];
        const group = svgElement('g', { class: device.status }, undefined, diagram);
        svgElement('rect', { x, y, width: 240, height: 78 }, undefined, group);
        svgElement('text', { x: x + 12, y: y + 23 }, device.label, group);
        svgElement('text', { x: x + 12, y: y + 45, class: 'address' }, device.address, group);
        svgElement('text', { x: x + 12, y: y + 65, class: 'badge' }, device.status.toUpperCase(), group);
    }
}

function render(data) {
    draw(data);
    const lab = document.querySelector('#lab-fields');
    lab.replaceChildren();
    for (const [key, title] of Object.entries(fields)) {
        const field = input(lab, title, data.lab[key], `lab.${key}`, key.endsWith('Port') ? 'number' : 'text');
        if (key === 'ap') field.required = false;
    }
    const devices = document.querySelector('#device-fields');
    devices.replaceChildren();
    for (const device of data.devices) {
        const group = element('fieldset', undefined, devices);
        element('legend', device.id, group);
        input(group, 'Label', device.label, `${device.id}.label`);
        const mapped = device.id === 'router' || device.id === 'host';
        const address = input(group, mapped ? 'Address (edit in Lab addressing above)' : 'Address / connection description', device.address, `${device.id}.address`);
        address.readOnly = mapped;
        const label = element('label', 'Verification status', group);
        const select = element('select', undefined, label);
        select.name = `${device.id}.status`;
        for (const state of ['planned', 'verified', 'blocked']) {
            const option = element('option', state, select);
            option.value = state;
            option.selected = state === device.status;
        }
    }
    const links = document.querySelector('#link-fields');
    links.replaceChildren();
    for (const link of data.links) input(links, `${link.from} -> ${link.to}`, link.label, `link.${link.id}`);
    const exclusions = document.querySelector('#exclusions');
    exclusions.replaceChildren();
    for (const exclusion of data.excludedSubnets) element('li', `${exclusion.cidr} - ${exclusion.reason}`, exclusions);
}

async function request(options) {
    const response = await fetch('/api/topology', options);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
    return data;
}

async function load() {
    current = await request();
    render(current);
    status.className = '';
    status.textContent = `Loaded saved revision ${current.revision}. No live network changes.`;
}

function showError(error) {
    status.className = 'error';
    status.textContent = error.message;
}

form.addEventListener('submit', async event => {
    event.preventDefault();
    const button = form.querySelector('button[type=submit]');
    button.disabled = true;
    try {
        const values = new FormData(form);
        const lab = Object.fromEntries(Object.keys(fields).map(key => [key, key.endsWith('Port') ? Number(values.get(`lab.${key}`)) : (key === 'ap' && !values.get('lab.ap')) ? null : values.get(`lab.${key}`)]));
        const devices = current.devices.map(device => ({
            id: device.id, label: values.get(`${device.id}.label`), address: values.get(`${device.id}.address`), status: values.get(`${device.id}.status`),
        }));
        for (const device of devices) {
            if (device.id === 'router') device.address = lab.ap ?? 'Existing LAN IP not yet confirmed';
            if (device.id === 'host') device.address = lab.host;
        }
        current = await request({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({
            expectedRevision: current.revision, lab, devices,
            links: current.links.map(link => ({ ...link, label: values.get(`link.${link.id}`) })),
        }) });
        render(current);
        status.className = '';
        status.textContent = `Saved revision ${current.revision}. Real networking is unchanged.`;
    } catch (error) {
        showError(error);
    } finally {
        button.disabled = false;
    }
});

document.querySelector('#reload').addEventListener('click', () => load().catch(showError));
await load().catch(showError);
