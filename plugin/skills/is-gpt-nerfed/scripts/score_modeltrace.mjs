import { readFileSync } from 'node:fs';
import { analyzeGlobalOutputs } from './vendor/modeltrace-v6.mjs';

const bank = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const outputs = JSON.parse(readFileSync(0, 'utf8'));
try {
  process.stdout.write(JSON.stringify(analyzeGlobalOutputs(outputs, bank)));
} catch (error) {
  process.stderr.write(error.message + '\n');
  process.exitCode = 1;
}
