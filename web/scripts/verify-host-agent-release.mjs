import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(__dirname, '..');
const repoRoot = path.resolve(webRoot, '..');

// The web image build copies only web/. With any repository marker next to web/, missing or
// differing sources outside web/ must fail; only a web-only context skips those comparisons.
const repoMarkers = ['.git', 'api', 'tools', 'scripts'].filter((name) => fs.existsSync(path.join(repoRoot, name)));
const fullRepo = repoMarkers.length > 0;
if (!fullRepo) {
	console.warn(
		'[verify-host-agent-release] web-only build context (no .git/api/tools/scripts next to web): skipped comparisons against tools/host-agent.ps1 and scripts/menu-sync-*.ps1; installer checks still run.',
	);
}

function read(relPath) {
	const candidates = [
		path.join(repoRoot, relPath),
		relPath.startsWith('web/') ? path.join(webRoot, relPath.slice(4)) : path.join(webRoot, relPath),
	];
	for (const abs of candidates) {
		if (fs.existsSync(abs)) return fs.readFileSync(abs, 'utf8');
	}
	throw new Error(`[verify-host-agent-release] Missing file: ${relPath}`);
}

function extract(label, text, pattern) {
	const match = text.match(pattern);
	if (!match) throw new Error(`[verify-host-agent-release] Missing ${label}`);
	return String(match[1] || '').trim();
}

const releaseText = read('web/src/modules/hostAgentRelease.ts');
const uiVersion = extract('REQUIRED_HOST_AGENT_VERSION', releaseText, /REQUIRED_HOST_AGENT_VERSION\s*=\s*['"]([^'"]+)['"]/);
const uiManageNo = extract('REQUIRED_HOST_AGENT_MANAGE_NO', releaseText, /REQUIRED_HOST_AGENT_MANAGE_NO\s*=\s*['"]([^'"]+)['"]/);

const installerText = read('web/public/nas/Install-Analytics-HostAgent.ps1');
const bundledVersion = extract('NAS installer $bundledAgentVersion', installerText, /^\$bundledAgentVersion\s*=\s*"([^"]+)"/m);
const bundledManageNo = extract('NAS installer $bundledAgentManageNo', installerText, /^\$bundledAgentManageNo\s*=\s*"([^"]+)"/m);
const embeddedAgentBase64 = extract(
	'NAS installer embedded host-agent.ps1',
	installerText,
	/\$agentScriptBase64\s*=\s*@'\r?\n([A-Za-z0-9+/=\r\n]+)\r?\n'@/,
);
const embeddedAgentText = Buffer.from(embeddedAgentBase64.replace(/\s+/g, ''), 'base64').toString('utf8');
const embeddedAgentVersion = extract('NAS installer embedded $AgentVersion', embeddedAgentText, /^\$AgentVersion\s*=\s*"([^"]+)"/m);
const embeddedAgentManageNo = extract('NAS installer embedded $AgentManageNo', embeddedAgentText, /^\$AgentManageNo\s*=\s*"([^"]+)"/m);

const checks = [
	['NAS installer bundled version', bundledVersion, uiVersion],
	['NAS installer bundled manageNo', bundledManageNo, uiManageNo],
	['NAS installer embedded version', embeddedAgentVersion, uiVersion],
	['NAS installer embedded manageNo', embeddedAgentManageNo, uiManageNo],
];

let agentVersion = bundledVersion;
let agentManageNo = bundledManageNo;
try {
	const agentText = read('tools/host-agent.ps1');
	agentVersion = extract('tools/host-agent.ps1 $AgentVersion', agentText, /^\$AgentVersion\s*=\s*"([^"]+)"/m);
	agentManageNo = extract('tools/host-agent.ps1 $AgentManageNo', agentText, /^\$AgentManageNo\s*=\s*"([^"]+)"/m);
	checks.push(
		['UI required version', uiVersion, agentVersion],
		['UI required manageNo', uiManageNo, agentManageNo],
		['NAS installer bundled version vs agent', bundledVersion, agentVersion],
		['NAS installer bundled manageNo vs agent', bundledManageNo, agentManageNo],
		['NAS installer embedded version vs agent', embeddedAgentVersion, agentVersion],
		['NAS installer embedded manageNo vs agent', embeddedAgentManageNo, agentManageNo],
		[
			'NAS installer embedded GFA retry code',
			embeddedAgentText.includes('gfa_performance_transient_retry') ? 'present' : 'missing',
			'present',
		],
		[
			'NAS installer embedded ad rank diagnosis code',
			embeddedAgentText.includes('naver_ads_exposure_status_cdp') ? 'present' : 'missing',
			'present',
		],
	);
} catch (e) {
	if (fullRepo) throw e;
	console.warn(`[verify-host-agent-release] tools/host-agent.ps1 unavailable; checked UI and bundled NAS installer only. ${e.message}`);
}

const menuSyncScriptNames = [
	'menu-sync-local-export.ps1',
	'menu-sync-nas-push.ps1',
	'menu-sync-nas-import.ps1',
	'menu-sync-db-reconcile.ps1',
	'menu-sync-tracking-gap-analyze.ps1',
	'menu-sync-tracking-gap-push.ps1',
];

function extractRegion(source, label, name) {
	const match = source.match(new RegExp(`# >>> ${name}\\r?\\n([\\s\\S]*?)\\r?\\n# <<< ${name}`));
	if (!match) throw new Error(`[verify-host-agent-release] Missing ${label} region ${name}`);
	return match[1].replace(/\r\n/g, '\n');
}

const installerGuard = extractRegion(installerText, 'installer', 'HOST_AGENT_LIFECYCLE_GUARD');
if (fullRepo) {
	checks.push([
		'lifecycle guard block',
		installerGuard,
		extractRegion(read('tools/host-agent.ps1'), 'agent', 'HOST_AGENT_LIFECYCLE_GUARD'),
	]);
}
checks.push(
	[
		'embedded menu_sync_disabled_by_policy',
		embeddedAgentText.includes('menu_sync_disabled_by_policy') ? 'present' : 'missing',
		'present',
	],
	[
		'embedded downgrade_not_allowed',
		embeddedAgentText.includes('downgrade_not_allowed') ? 'present' : 'missing',
		'present',
	],
	[
		'installer policy default OFF',
		installerText.includes('{"schemaVersion":1,"menuSyncEnabled":false}') ? 'present' : 'missing',
		'present',
	],
	[
		'installer policy ON literal',
		/menuSyncEnabled"\s*:\s*true/.test(installerText) ? 'present' : 'absent',
		'absent',
	],
	[
		'installer menu sync stub variable',
		installerText.includes('$unsupportedMenuSyncScript') ? 'present' : 'absent',
		'absent',
	],
);

const bundleRegion = extractRegion(installerText, 'installer', 'MENU_SYNC_SCRIPTS_BUNDLE');
const bundleBase64 = bundleRegion.match(/@'\n([A-Za-z0-9+/=\n]+)\n'@/);
if (!bundleBase64) throw new Error('[verify-host-agent-release] menu sync script bundle is missing');
const bundle = JSON.parse(Buffer.from(bundleBase64[1].replace(/\s+/g, ''), 'base64').toString('utf8'));
for (const name of menuSyncScriptNames) {
	const bundled = Buffer.from(String(bundle?.files?.[name] || ''), 'base64');
	if (fullRepo) {
		const repoBytes = fs.readFileSync(path.join(repoRoot, 'scripts', name));
		checks.push([`menu sync script bytes ${name}`, bundled.equals(repoBytes) ? 'match' : 'mismatch', 'match']);
	}
	checks.push(
		[
			`menu sync script present ${name}`,
			bundled.length > 0 ? 'present' : 'missing',
			'present',
		],
		[
			`menu sync script stub ${name}`,
			bundled.toString('utf8').includes('not_supported_in_standalone_host_agent') ? 'present' : 'absent',
			'absent',
		],
	);
}

const updateStart = installerText.indexOf('$updateScript = @"');
const updateEnd = updateStart >= 0 ? installerText.indexOf('"@', updateStart + 20) : -1;
const updateScript = updateStart >= 0 && updateEnd > updateStart ? installerText.slice(updateStart, updateEnd) : '';
checks.push(
	['updater does not pass AllowDowngrade', updateScript.includes('AllowDowngrade') ? 'present' : 'absent', 'absent'],
	['updater defers exit 75', updateScript.includes('installer_exit_75') ? 'present' : 'missing', 'present'],
	['updater skips downgrade', updateScript.includes('skip: downgrade') ? 'present' : 'missing', 'present'],
);

const failures = checks.filter(([, actual, expected]) => actual !== expected);
if (failures.length > 0) {
	for (const [label, actual, expected] of failures) {
		console.error(`[verify-host-agent-release] ${label} mismatch: actual=${actual} expected=${expected}`);
	}
	process.exit(1);
}

for (const relPath of ['web/src/modules/layout/AppShell.tsx', 'web/src/modules/settings/DataCollectionView.tsx']) {
	const text = read(relPath);
	if (/REQUIRED_HOST_AGENT_VERSION\s*=\s*['"]/.test(text) || /REQUIRED_HOST_AGENT_MANAGE_NO\s*=\s*['"]/.test(text)) {
		console.error(`[verify-host-agent-release] ${relPath} must import hostAgentRelease constants instead of hardcoding them.`);
		process.exit(1);
	}
}

console.log(`[verify-host-agent-release] ok version=${agentVersion} manageNo=${agentManageNo}`);
