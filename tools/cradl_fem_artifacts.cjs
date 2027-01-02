#!/usr/bin/env node
'use strict';

const path = require('node:path');

function artifactClient() {
  const modules = process.env.CRADL_ACTIONS_ARTIFACT_NODE_MODULES;
  if (!modules) throw new Error('CRADL_ACTIONS_ARTIFACT_NODE_MODULES is unset');
  const { DefaultArtifactClient } = require(path.join(modules, '@actions', 'artifact'));
  return new DefaultArtifactClient();
}

function findBy() {
  const [repositoryOwner, repositoryName] = (process.env.GITHUB_REPOSITORY || '').split('/');
  const workflowRunId = Number(process.env.GITHUB_RUN_ID);
  const token = process.env.GITHUB_TOKEN;
  if (!repositoryOwner || !repositoryName || !Number.isFinite(workflowRunId) || !token) {
    throw new Error('GitHub artifact lookup requires repository, run ID and GITHUB_TOKEN');
  }
  return { repositoryOwner, repositoryName, workflowRunId, token };
}

async function main() {
  const [command, ...args] = process.argv.slice(2);
  const client = artifactClient();
  if (command === 'upload') {
    const [name, rootDirectory, ...relativeFiles] = args;
    if (!name || !rootDirectory || !relativeFiles.length) {
      throw new Error('usage: upload ARTIFACT_NAME ROOT_DIRECTORY FILE...');
    }
    const files = relativeFiles.map(file => path.resolve(rootDirectory, file));
    const response = await client.uploadArtifact(name, files, rootDirectory, {
      retentionDays: 7,
    });
    process.stdout.write('Uploaded ' + name + ': artifact ' + response.id +
      ', ' + response.size + ' bytes\n');
    return;
  }
  if (command === 'download' || command === 'download-iterate') {
    const [namePrefix, currentAttemptText, destination] = args;
    const currentAttempt = Number(currentAttemptText);
    if (!namePrefix || !Number.isInteger(currentAttempt) || !destination) {
      throw new Error('usage: download[-iterate] NAME_PREFIX CURRENT_ATTEMPT DESTINATION');
    }
    const lookup = findBy();
    const listed = await client.listArtifacts({ findBy: lookup });
    const candidates = listed.artifacts
      .map(item => {
        const match = command === 'download-iterate'
          ? item.name.match(/-attempt-([0-9]+)-cycle-([0-9]+)(?:-upload-([0-9]+))?$/)
          : item.name.match(/-attempt-([0-9]+)$/);
        return match ? {
          ...item,
          attempt: Number(match[1]),
          cycle: command === 'download-iterate' ? Number(match[2]) : 0,
          upload: command === 'download-iterate' ? Number(match[3] || 0) : 0,
        } : null;
      })
      .filter(item => item && item.name.startsWith(namePrefix) && item.attempt < currentAttempt)
      .sort((left, right) =>
        right.attempt - left.attempt ||
        right.cycle - left.cycle ||
        right.upload - left.upload ||
        Number(right.id) - Number(left.id));
    if (!candidates.length) {
      process.stdout.write('No prior-attempt artifact found for ' + namePrefix + '\\n');
      process.exitCode = 3;
      return;
    }
    const selected = candidates[0];
    const downloaded = await client.downloadArtifact(selected.id, {
      path: destination,
      findBy: lookup,
    });
    process.stdout.write('Downloaded ' + selected.name + ' (attempt ' +
      selected.attempt + (command === 'download-iterate' ? ', cycle ' + selected.cycle : '') +
      ') to ' + downloaded.downloadPath + '\\n');
    return;
  }
  throw new Error('command must be upload, download or download-iterate');
}

main().catch(error => {
  process.stderr.write(String(error && error.stack ? error.stack : error) + '\n');
  process.exitCode = 1;
});
