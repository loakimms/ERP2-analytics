import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, '../..');
const agentPath = path.join(repoRoot, 'tools', 'host-agent.ps1');
const installerPath = path.join(repoRoot, 'web', 'public', 'nas', 'Install-Analytics-HostAgent.ps1');

const agentText = fs.readFileSync(agentPath, 'utf8');
const version = agentText.match(/^\$AgentVersion\s*=\s*"([^"]+)"/m)?.[1];
const manageNo = agentText.match(/^\$AgentManageNo\s*=\s*"([^"]+)"/m)?.[1];
if (!version || !manageNo) {
	throw new Error('tools/host-agent.ps1 version markers not found');
}

const agentBase64 = Buffer.from(agentText, 'utf8')
	.toString('base64')
	.match(/.{1,120}/g)
	.join('\r\n');

let installerText = fs.readFileSync(installerPath, 'utf8');
installerText = installerText.replace(/^\$bundledAgentVersion\s*=\s*"[^"]+"/m, `$bundledAgentVersion = "${version}"`);
installerText = installerText.replace(/^\$bundledAgentManageNo\s*=\s*"[^"]+"/m, `$bundledAgentManageNo = "${manageNo}"`);

let updatedBlocks = 0;
installerText = installerText.replace(
	/(\$agentScript = \[Text\.Encoding\]::UTF8\.GetString\(\[Convert\]::FromBase64String\(@'\r?\n)([A-Za-z0-9+/=\r\n]+)(\r?\n'@\)\))/,
	(_match, prefix, _oldBase64, suffix) => {
		updatedBlocks += 1;
		return `${prefix}${agentBase64}${suffix}`;
	},
);
installerText = installerText.replace(
	/(\$agentScriptBase64 = @'\r?\n)([A-Za-z0-9+/=\r\n]+)(\r?\n'@)/,
	(_match, prefix, _oldBase64, suffix) => {
		updatedBlocks += 1;
		return `${prefix}${agentBase64}${suffix}`;
	},
);

if (updatedBlocks !== 2) {
	throw new Error(`expected 2 embedded agent blocks, updated ${updatedBlocks}`);
}

const menuSyncScriptNames = [
	'menu-sync-local-export.ps1',
	'menu-sync-nas-push.ps1',
	'menu-sync-nas-import.ps1',
	'menu-sync-db-reconcile.ps1',
	'menu-sync-tracking-gap-analyze.ps1',
	'menu-sync-tracking-gap-push.ps1',
];

function extractRegion(source, name) {
	const match = source.match(new RegExp(`# >>> ${name}\\r?\\n([\\s\\S]*?)\\r?\\n# <<< ${name}`));
	if (!match) throw new Error(`missing region ${name}`);
	return match[1];
}

function replaceRegion(source, name, body) {
	const pattern = new RegExp(`# >>> ${name}\\r?\\n[\\s\\S]*?\\r?\\n# <<< ${name}`, 'g');
	const found = source.match(pattern);
	if (!found || found.length !== 1) {
		throw new Error(`expected 1 ${name} region, found ${found ? found.length : 0}`);
	}
	const normalized = body.replace(/\r?\n/g, '\r\n').replace(/\r\n$/, '');
	const block = `# >>> ${name}\r\n${normalized}\r\n# <<< ${name}`;
	return source.replace(pattern, () => block);
}

const guardBody = extractRegion(agentText, 'HOST_AGENT_LIFECYCLE_GUARD');
if (!guardBody.includes('function Enter-HostAgentLifecycleLock') || !guardBody.includes('function Compare-HostAgentManageNo')) {
	throw new Error('host-agent lifecycle guard block is incomplete');
}
installerText = replaceRegion(installerText, 'HOST_AGENT_LIFECYCLE_GUARD', guardBody);

const bundleFiles = {};
for (const name of menuSyncScriptNames) {
	const bytes = fs.readFileSync(path.join(repoRoot, 'scripts', name));
	if (bytes.includes(Buffer.from('not_supported_in_standalone_host_agent'))) {
		throw new Error(`repo menu sync script is a stub: ${name}`);
	}
	bundleFiles[name] = bytes.toString('base64');
}
const bundleJson = JSON.stringify({ schemaVersion: 1, files: bundleFiles });
const bundleBase64 = Buffer.from(bundleJson, 'utf8').toString('base64').match(/.{1,120}/g).join('\r\n');
installerText = replaceRegion(
	installerText,
	'MENU_SYNC_SCRIPTS_BUNDLE',
	`$menuSyncScriptsBundleBase64 = @'\r\n${bundleBase64}\r\n'@`,
);

fs.writeFileSync(installerPath, installerText, 'utf8');
console.log(`[sync-host-agent-installer] ${version} ${manageNo} -> ${installerPath}`);
