import { createHash } from 'node:crypto';
import { readFileSync, realpathSync } from 'node:fs';
import { basename, dirname, join, isAbsolute } from 'node:path';
import { pathToFileURL } from 'node:url';
import { createInterface } from 'node:readline';

const gen = process.env.DZIP_GENERATION_PATH;
const sdk = join(process.env.AUTORAG_CHECKOUT, 'dist/index.js');
const digest = createHash('sha256').update(readFileSync(sdk)).digest('hex');
if (digest !== JSON.parse(readFileSync(join(gen, 'index-format.json'))).sdk) throw Error('SDK digest');
const { AutoRAGAgent } = await import(pathToFileURL(sdk).href);
const cache = new Map();
const emit = value => process.stdout.write('DZIP ' + JSON.stringify(value) + '\n');
emit({ ready: true });
for await (const line of createInterface({ input: process.stdin })) {
  try {
    const { target, query, law } = JSON.parse(line);
    if (!/^(catalog|n[a-f0-9]+|laws|l[0-9]+)$/.test(target)) throw Error('target');
    const docs = realpathSync(join(gen, 'pages', target, 'corpus'));
    const workspace = realpathSync(join(gen, 'page-index', law ? 'bm25' : 'hybrid', target));
    process.chdir(workspace); // One serial request per isolated worker.
    if (!cache.has(target)) {
      cache.set(target, new AutoRAGAgent({
        searchPaths: [docs], workspacePath: workspace, routeMode: 'local', permissionMode: 'readonly',
        persistPiSessions: false, piAgentDir: join(process.env.AUTORAG_HOME, 'pi'),
        piSessionDir: join(process.env.AUTORAG_HOME,'sessions'), memoryPath: join(process.env.AUTORAG_HOME,'memory.json'),
        memoryEmbedder: false, rankingLog: false,
        minSync: { autoInstall: false, sparse: { id: 'none' }, bm25: { enabled: true, language: 'multilingual' },
          embedder: law ? { id: 'none' } : { id: 'native:Qwen/Qwen3-Embedding-0.6B', dimension: 1024 } },
        webSearch: false, rerank: false, visualParse: false, jikji: false, everything: false, fsearch: false, dupey: false, filee: false
      }));
    }
    const found = await cache.get(target).retrieveWithDiagnostics(query, { topK: 14 });
    const hits = found.results.map(hit => {
      if (!isAbsolute(hit.source) || dirname(realpathSync(hit.source)) !== docs) throw Error('invalid source');
      return { file: basename(hit.source), source: realpathSync(hit.source), method: hit.metadata.method };
    });
    emit({ hits, warnings: (found.diagnostics?.warnings ?? []).map(w => w.code) });
  } catch (error) {
    emit({ error: error.name });
  }
}
