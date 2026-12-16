const SUPPLY_TABS = new Set(['supplyQueue', 'supplyOriginal', 'supplyCard', 'supplyCanvas']);
const PLC_TABS = new Set(['projects', 'canvas', 'signalcheck']);
const COMMON_TABS = new Set(['preview', 'files', 'storage', 'settings']);

export const normalizeWorkspace = (value) => ['plc', 'supply', 'sales'].includes(value) ? value : 'general';
export const defaultTab = (workspace) => workspace === 'supply' ? 'supplyQueue' : 'preview';
export function tabAllowed(workspace, tab) {
  return COMMON_TABS.has(tab) || (workspace === 'supply' && SUPPLY_TABS.has(tab)) ||
    (workspace === 'plc' && PLC_TABS.has(tab)) || (workspace === 'sales' && tab === 'tenders');
}
