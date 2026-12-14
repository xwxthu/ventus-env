"""Small independent checks for postprocessing and selection, without network or RTL."""
from itertools import permutations
from unittest import TestCase
from alu import VISIBLE, hidden
from domain import cover
from edits import extra, rank, select
from sensitivity import COPY, random_first
from trial import patch


class SearchTests(TestCase):
    def test_disjoint(self):
        self.assertTrue(set(extra()).isdisjoint(hidden()))
        self.assertEqual(len(set(extra())),640)
        self.assertNotIn(COPY,extra()+VISIBLE+hidden())

    def test_stable(self):
        edits=[dict(line=100,new='+'),dict(line=101,new='&'),dict(line=101,new='|')]
        self.assertEqual(rank(edits,{}),[0,1,2])
        self.assertEqual(rank(edits,dict(line=101,new='|')),[2,1,0])
        self.assertEqual(rank(edits,dict(line=101,new='?')),[1,2,0])

    def test_first_survivor(self):
        pool=dict(edits=[{'line':100+i} for i in range(3)],visible=[1,-1,-1],probe={'1':3,'2':-1})
        self.assertEqual(select(pool,{},2,True),(None,2))
        self.assertEqual(select(pool,{},3,True),(2,3))
        self.assertEqual(select(pool,{},3,False),(1,2))
        self.assertEqual(select(pool,{'line':102},1,True),(2,1))

    def test_copy_and_cover(self):
        self.assertEqual(cover([]),[])
        self.assertEqual(cover([[2,9],[3,9]]),[9])
        self.assertEqual(cover([[2],[3]]),[2,3])

    def test_order_expectation(self):
        draws=list(permutations('TFFxx'))
        for b in range(7):
            good=sum(next((c for c in order[:b] if c!='x'),'')=='T' for order in draws)
            self.assertAlmostEqual(random_first(5,3,1,b),good/len(draws))

    def test_token(self):
        src='\n'*95+'  assign io_out = io_in1[2] | io_in2[2];\n'
        edit=dict(line=96,old='2',new='3',occurrence=2)
        self.assertIn('io_in1[2] | io_in2[3]',patch(src,edit))
        with self.assertRaises(ValueError):
            patch(src,dict(edit,new='3 + 4'))
