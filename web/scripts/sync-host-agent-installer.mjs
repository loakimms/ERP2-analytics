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

fs.writeFileSync(installerPath, installerText, 'utf8');
console.log(`[sync-host-agent-installer] ${version} ${manageNo} -> ${installerPath}`);
