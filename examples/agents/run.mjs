// A second, independently implemented agent client using Node's native fetch.
// It reads the server's permitted actions; it is intentionally not an LLM demo.
import {GovernedClient} from '../../sdk/javascript/client.mjs';

const root = process.env.STEERARCO_AGENT_ROOT;
if (!root) throw new Error('STEERARCO_AGENT_ROOT_REQUIRED');
const client = new GovernedClient(process.env.STEERARCO_API_URL, process.env.STEERARCO_AGENT_TOKEN,
  {allowPrivateHTTP: process.env.STEERARCO_INTERNAL_HTTP === '1'});
const observations = await client.observations(root);
const permitted = observations.permitted_actions;
const action = process.argv[2];
if (!action || !Array.isArray(permitted) || !permitted.some(item => (typeof item === 'string' ? item : item.name) === action))
  throw new Error('EXPLICIT_PERMITTED_ACTION_REQUIRED');
const key = process.env.STEERARCO_COMMAND_KEY;
if (!key) throw new Error('STEERARCO_COMMAND_KEY_REQUIRED');
console.log(JSON.stringify(await client.submitSegment(root, action, {}, key)));
console.log(JSON.stringify(await client.status(root)));
