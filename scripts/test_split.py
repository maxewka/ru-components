"""Regression and independent exhaustive checks for split inventory."""
import itertools,random,unittest
from decimal import Decimal, ROUND_HALF_UP
from test_production import fixture,add
from production import solve


class SplitTests(unittest.TestCase):
    def test_shortage_deadline_and_vendor_limits(self):
        d=fixture(1,3)
        for j in range(3):
            add(d,0,j,j+1,high=40,prep=j)
        s=dict(boards=100,split=True,extra=0)
        self.assertEqual(solve(d,dict(s,split=False))['covered'],0)
        p=solve(d,s)
        a=p['lines'][0]
        self.assertEqual((p['split_count'],p['parts'],a['buy'],a['days'],a['unit']),(1,180,100,7,None))
        self.assertEqual([x['buy'] for x in a['lots']],[40,40,20])
        self.assertEqual(solve(d,dict(s,deadline=6))['covered'],0)
        d['prices'][-1][10]=None
        self.assertIsNone(solve(d,s)['lines'][0]['days'])
        self.assertEqual(solve(d,dict(s,deadline=100))['covered'],0)
        self.assertEqual(solve(d,dict(s,vendors=[{},{},{'enabled':False}]))['covered'],0)

    def test_no_brand_part_or_same_vendor_mixing(self):
        d=fixture(1)
        s=dict(boards=10,split=True)
        for j in (0,0,1):
            add(d,0,j,1,high=7)
        d['prices'][2][3]='Other'
        self.assertEqual(solve(d,s)['covered'],0)
        add(d,0,1,1,'X',high=7)
        self.assertEqual(solve(d,dict(s,approved=['X']))['covered'],0)
        add(d,0,0,1,'X',high=7)
        a=solve(d,dict(s,approved=['X']))['lines'][0]
        self.assertEqual((a['part'],a['buy'],len(a['lots'])),('X',10,2))

    def test_minimums_and_shipping(self):
        d=fixture(2)
        for i in range(2):
            add(d,i,0,1,high=7)
            add(d,i,1,2,high=10)
        s=dict(boards=10,split=True,extra=0,vendors=[{'cdek':5},{'cdek':3}])
        p=solve(d,s)
        self.assertEqual((p['parts'],p['shipping'],p['split_count']),(26,8,2))
        d['minima']=[0,20]
        self.assertEqual(solve(d,s)['parts'],30)
        s['vendors'][0]['cdek']=10
        p=solve(d,s)
        self.assertEqual((p['parts'],p['shipping'],p['split_count']),(40,3,0))

    def test_moq_step_rounding_and_stock(self):
        d=fixture(1)
        add(d,0,0,1.005,low=5,high=8,step=3)
        add(d,0,1,2.005,low=4,high=8,step=5)
        s=dict(boards=12,stock={'P0':2},split=True,extra=9)
        self.assertEqual(solve(d,s)['covered'],0)
        p=solve(d,dict(s,extra=10))
        a=p['lines'][0]
        self.assertEqual((a['need'],a['extra'],a['cost']),(10,1,16.06))
        self.assertEqual([l['cost'] for l in a['lots']],[6.03,10.03])
        with self.assertRaises(ValueError):solve(d,dict(s,split=1))

    def test_strict_exhaustive(self):
        rng=random.Random(274)
        for trial in range(30):
            d=fixture(1,3)
            need=rng.randint(3,10)
            options=[]
            fees=[rng.randint(0,3) for _ in range(3)]
            d['minima']=[rng.randint(0,5) for _ in range(3)]
            for j in range(3):
                low=rng.randint(1,3)
                high=rng.randint(low,12)
                step=rng.randint(1,3)
                rate=rng.randint(1,4)+0.005
                add(d,0,j,rate,low=low,high=high,step=step)
                opts=[(0,0)]
                for n in range(low,high+1):
                    cost=int((Decimal(str(rate))*n*100).to_integral_value(rounding=ROUND_HALF_UP))
                    if n%step==0 and cost>=d['minima'][j]*100:
                        opts.append((n,cost+100*fees[j]))
                options.append(opts)
            ref=min(((sum(c for n,c in combo),sum(n>0 for n,c in combo)) for combo in itertools.product(*options)
                     if sum(n for n,c in combo)==need),default=(0,0))
            plan=solve(d,dict(boards=need,split=True,extra=0,vendors=[{'cdek':f} for f in fees]))
            self.assertEqual((round(plan['total']*100),len(plan['lines'][0]['lots'])),ref,trial)
            self.assertTrue(plan['optimal'])


if __name__=='__main__':unittest.main()
