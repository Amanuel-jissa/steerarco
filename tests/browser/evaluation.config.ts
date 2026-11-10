import { resolve } from 'node:path';
import { defineConfig } from '../../client/node_modules/@playwright/test/index.mjs';
const evidence=process.env.STEERARCO_BROWSER_EVIDENCE||'/tmp/steerarco-evaluation-browser-evidence';
export default defineConfig({testDir:'.',testMatch:'evaluation.test.ts',timeout:90_000,expect:{timeout:12_000},workers:1,fullyParallel:false,
  reporter:[['list'],['json',{outputFile:resolve(evidence,'results.json')}],['junit',{outputFile:resolve(evidence,'junit.xml')}]],
  outputDir:resolve(evidence,'artifacts'),use:{baseURL:process.env.STEERARCO_EVALUATION_URL||'http://localhost:8921',
    headless:true,browserName:'chromium',viewport:{width:1440,height:1000},launchOptions:{executablePath:'/usr/bin/chromium',args:['--no-sandbox']},
    trace:'retain-on-failure',screenshot:'only-on-failure'}});
