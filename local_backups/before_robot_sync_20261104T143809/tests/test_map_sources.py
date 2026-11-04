import unittest
from car_base.navigation_data import map_source_topics,select_map_source


class MapSourceTests(unittest.TestCase):
    def publisher(self,gid='a'):
        return {'node':'grid','namespace':'/cartographer','gid':gid*48,'type':'nav_msgs/msg/OccupancyGrid'}

    def test_explicit_topics_are_bounded_and_not_arbitrary_paths(self):
        self.assertEqual(map_source_topics({'map_topic':'/map','map_fallback_topics':['/cartographer/map','/map']}),['/map','/cartographer/map'])
        for topic in ['map','/../map','/map*','/map;stop']:
            with self.assertRaises(ValueError):map_source_topics({'map_topic':topic})

    def test_fallback_requires_a_received_map_from_the_same_publisher(self):
        topics=['/map','/cartographer/map'];pubs={'/map':[self.publisher('b')],'/cartographer/map':[self.publisher()]}
        fallback,_=select_map_source(['/cartographer/map'],pubs,'map')
        available={'/cartographer/map':{'source_reference':fallback['reference']}}
        chosen,_=select_map_source(topics,pubs,'map',available)
        self.assertEqual(chosen['topic'],'/cartographer/map')
        primary,_=select_map_source(['/map'],pubs,'map');available['/map']={'source_reference':primary['reference']}
        self.assertEqual(select_map_source(topics,pubs,'map',available)[0]['topic'],'/map')

    def test_duplicate_primary_is_not_masked_by_a_fallback(self):
        pubs={'/map':[self.publisher('a'),self.publisher('b')],'/cartographer/map':[self.publisher('c')]}
        chosen,error=select_map_source(['/map','/cartographer/map'],pubs,'map')
        self.assertIsNone(chosen);self.assertIn('多个',error)

    def test_source_restart_changes_reference_but_map_updates_do_not(self):
        first,_=select_map_source(['/map'],{'/map':[self.publisher('a')]},'map')
        second,_=select_map_source(['/map'],{'/map':[self.publisher('b')]},'map')
        self.assertNotEqual(first['reference'],second['reference'])
        old={'/map':{'source_reference':first['reference'],'version':'old'}}
        self.assertIsNone(select_map_source(['/map'],{'/map':[self.publisher('b')]},'map',old)[0])
        old['/map']['version']='new'
        self.assertEqual(select_map_source(['/map'],{'/map':[self.publisher('a')]},'map',old)[0]['reference'],first['reference'])


if __name__=='__main__':unittest.main()
