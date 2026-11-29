import { createCanvas, CanvasError, joinSession } from '@github/copilot-sdk/extension';
import { fileURLToPath } from 'node:url';
import declaration from './extension.json' with { type: 'json' };
import { loadTopology, updateTopology, TopologyError } from './topology.mjs';
import { startServer } from './server.mjs';

const topologyPath = fileURLToPath(new URL('../../../topology.json', import.meta.url));
const instances = new Map();

async function reportErrors(operation) {
    try {
        return await operation();
    } catch (error) {
        throw new CanvasError(error instanceof TopologyError ? error.code : 'storage_error', error.message);
    }
}

const handlers = {
    get_topology: () => reportErrors(() => loadTopology(topologyPath)),
    update_topology: ({ input }) => reportErrors(() => updateTopology(topologyPath, input)),
};

const session = await joinSession({
    canvases: declaration.canvases.map(canvas => createCanvas({
        ...canvas,
        actions: canvas.actions.map(action => ({ ...action, handler: handlers[action.name] })),
        open: ({ instanceId }) => reportErrors(async () => {
            await loadTopology(topologyPath);
            if (!instances.has(instanceId)) {
                instances.set(instanceId, startServer(topologyPath, message => session.log(message)));
            }
            try {
                return { url: (await instances.get(instanceId)).url };
            } catch (error) {
                instances.delete(instanceId);
                throw error;
            }
        }),
        onClose: async ({ instanceId }) => {
            const instance = instances.get(instanceId);
            if (instance) {
                await (await instance).close();
                instances.delete(instanceId);
            }
        },
    })),
});
