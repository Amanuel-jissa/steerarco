"""Local smoke coverage only; see tests/cases.json for required production tests."""
import unittest,itertools,json,pickle
from kernel_model import *

def ledger():return Ledger({s:{'send_ops':1,'write_ops':2,'attempt_calls':3,'app_egress_bytes':3600} for s in ['root','A','B']})
class ContractLab(unittest.TestCase):
    def test_T01_both_serialized_reservation_orders(self):
        for a,b in itertools.permutations(['A','B']):
            L=ledger();L.reserve(a,['root',a],'send_ops',1)
            with self.assertRaisesRegex(Rejected,'BUDGET_EXCEEDED'):L.reserve(b,['root',b],'send_ops',1)
            self.assertEqual(L.budgets['root']['send_ops'].held,1);L.invariant()
    def test_T02_lost_response_and_same_key_replay(self):
        L=ledger();P=FakeProvider();o=Operation('op','H',L,['root','A'],P,replay=True)
        o.reserve();o.attempt('accept_drop');self.assertEqual(o.state,'OUTCOME_UNKNOWN')
        self.assertEqual(L.budgets['root']['send_ops'].held,1)
        o.attempt();self.assertEqual(o.state,'SUCCEEDED');self.assertEqual(len(P.effects),1)
        self.assertEqual(L.budgets['root']['attempt_calls'].spent,2)
        self.assertEqual(L.budgets['root']['app_egress_bytes'].spent,2400)
    def test_T03_reference_restart_snapshot_keeps_unknown_hold(self):
        L=ledger();P=FakeProvider();o=Operation('op','H',L,['root'],P)
        o.reserve();o.attempt('accept_drop');o=pickle.loads(pickle.dumps(o))
        self.assertEqual(o.state,'OUTCOME_UNKNOWN');self.assertEqual(o.ledger.budgets['root']['send_ops'].held,1)
        with self.assertRaises(Rejected):o.attempt()
    def test_T04_payload_immutable(self):
        o=Operation('op','H1',ledger(),['root'],FakeProvider())
        with self.assertRaisesRegex(Rejected,'HASH_MISMATCH'):o.mutate('H2')
    def test_T05_newer_human_edit_preserved(self):
        d=Document();d.prepare_and_write();d.human_edit();self.assertFalse(d.restore())
        self.assertEqual(d.head,'v7');self.assertTrue(d.pin);self.assertEqual(d.obligation,'CONFLICT')
    def test_T05_restore_creates_new_version(self):
        d=Document();d.prepare_and_write();self.assertTrue(d.restore())
        self.assertEqual(d.head,'v8');self.assertEqual(d.versions['v8'],'original');self.assertIn('v6',d.versions)
    def test_T06_cleanup_rejects_pin(self):
        d=Document();d.prepare_and_write()
        with self.assertRaisesRegex(Rejected,'PINNED_DEPENDENCY'):d.cleanup()
    def test_T08_revocation_blocks_attempt(self):
        L=ledger();P=FakeProvider();o=Operation('op','H',L,['root'],P);o.reserve();o.policy=False
        with self.assertRaisesRegex(Rejected,'POLICY_DENIED'):o.attempt()
        self.assertEqual(P.effects,[]);self.assertEqual(o.attempts,0)
    def test_T09_depth_limit_is_not_unsat(self):
        self.assertEqual(bounded_path({'a':['b'],'b':['g']},'a','g',1),'SEARCH_LIMIT')
        self.assertEqual(bounded_path({'a':[]},'a','g',1),'UNSAT_PROVEN_FOR_SCOPED_MODEL')
    def test_T20_integer_boundaries(self):
        self.assertEqual(uint63('9007199254740993'),9007199254740993)
        self.assertEqual(uint63(str(MAX)),MAX)
        for x in ['01','-0','+1','1e3',str(MAX+1),1,1.0]:
            with self.assertRaises(Rejected):uint63(x)
    def test_T21_canonical_and_duplicate_keys(self):
        self.assertEqual(digest('test',{'z':'9007199254740993','a':'አ'}),digest('test',{'a':'አ','z':'9007199254740993'}))
        with self.assertRaises(Rejected):strict_loads('{"x":"1","x":"2"}')
        with self.assertRaises(Rejected):canonical({'x':1})
        with self.assertRaises(Rejected):canonical({'x':'\ud800'})
    def test_T25_not_unknown_cannot_create_permission(self):
        self.assertEqual(truth_not('UNKNOWN'),'UNKNOWN');self.assertEqual(truth_not('CONFLICT'),'UNKNOWN')
    def test_T27_all_effect_guards_read_prestate(self):
        eff=[('add','x'),('when','x',('add','y'))]
        for p in itertools.permutations(eff):self.assertEqual(effect_diff({'x':False,'y':False},p),{'x':True,'y':False})
    def test_T28_conflicting_effects_rejected(self):
        with self.assertRaises(Rejected):effect_diff({},[('add','x'),('del','x')])
    def test_T33_amendment_cannot_refund_hold(self):
        L=ledger();L.reserve('op',['root','A'],'send_ops',1)
        with self.assertRaises(Rejected):L.amend('root','send_ops',0)
        L.invariant()
    def test_T34_duplicate_settlement_once(self):
        L=ledger();L.reserve('restore-obligation',['root'],'write_ops',1);L.settle('restore-obligation',True);L.settle('restore-obligation',True)
        self.assertEqual(L.budgets['root']['write_ops'].spent,1);self.assertEqual(L.budgets['root']['write_ops'].held,0)
    def test_T36_cutoff_blocks_replay(self):
        L=ledger();P=FakeProvider();o=Operation('op','H',L,['root'],P,True)
        o.reserve();o.attempt('accept_drop');P.advance(23*3600)
        with self.assertRaisesRegex(Rejected,'RETRY_WINDOW_CLOSED'):o.attempt()
        self.assertEqual(len(P.effects),1);self.assertEqual(L.budgets['root']['send_ops'].held,1)
    def test_T36_provider_alone_does_not_protect_after_expiry(self):
        P=FakeProvider();P.send('K','H');P.advance(86400);P.send('K','H');self.assertEqual(len(P.effects),2)
    def test_T38_contradictory_receipt_rejected(self):
        L=ledger();L.reserve('op',['root'],'send_ops',1);L.settle('op',True)
        with self.assertRaisesRegex(Rejected,'RECEIPT_CONFLICT'):L.settle('op',False)
        self.assertEqual(L.budgets['root']['send_ops'].spent,1)
    def test_no_effect_still_charges_attempt_bytes(self):
        L=ledger();o=Operation('op','H',L,['root'],FakeProvider());o.reserve();o.attempt('reject')
        self.assertEqual(L.budgets['root']['send_ops'].held,0);self.assertEqual(L.budgets['root']['send_ops'].spent,0)
        self.assertEqual(L.budgets['root']['attempt_calls'].spent,1);self.assertEqual(L.budgets['root']['app_egress_bytes'].spent,1200)
if __name__=='__main__':unittest.main()
