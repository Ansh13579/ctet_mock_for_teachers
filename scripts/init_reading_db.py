"""Initialize the Related Reading cache in this stack's Aurora Express cluster."""
from argparse import ArgumentParser
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sys
import time

import boto3
from pg8000.dbapi import InterfaceError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.reading_cache import connect

SCALING = {'MinCapacity': 0, 'MaxCapacity': 1, 'SecondsUntilAutoPause': 300}


def provision(rds, stack):
    prefix = stack.lower()
    if len(prefix) > 55:
        prefix = prefix[:43].rstrip('-') + '-' + sha256(stack.encode()).hexdigest()[:10]
    name = prefix + '-reading'

    def describe():
        return rds.describe_db_clusters(DBClusterIdentifier=name)['DBClusters'][0]

    try:
        cluster = describe()
        if {'Key': 'abhyas:stack', 'Value': stack} not in cluster.get('TagList', []):
            raise RuntimeError('Aurora cluster name is already used by another deployment.')
    except rds.exceptions.DBClusterNotFoundFault:
        rds.create_db_cluster(DBClusterIdentifier=name, Engine='aurora-postgresql',
                              WithExpressConfiguration=True, Tags=[{'Key': 'abhyas:stack', 'Value': stack}])
    rds.get_waiter('db_cluster_available').wait(DBClusterIdentifier=name,
                                               WaiterConfig={'Delay': 5, 'MaxAttempts': 48})
    cluster = describe()
    if not all(cluster['ServerlessV2ScalingConfiguration'].get(k) == v for k, v in SCALING.items()):
        rds.modify_db_cluster(DBClusterIdentifier=name, ApplyImmediately=True, ServerlessV2ScalingConfiguration=SCALING)
        for _ in range(12):
            cluster = describe()
            if all(cluster['ServerlessV2ScalingConfiguration'].get(k) == v for k, v in SCALING.items()):
                break
            time.sleep(5)
        else:
            raise RuntimeError('Aurora did not confirm the requested auto-pause and capacity settings.')
    if not cluster.get('IAMDatabaseAuthenticationEnabled') or cluster.get('Port') != 5432:
        raise RuntimeError('Expected an IAM-enabled Aurora Express writer endpoint.')
    return cluster


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('stack')
    parser.add_argument('--region', required=True)
    parser.add_argument('--profile')
    args = parser.parse_args()
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    with closing(session.client('rds')) as rds:
        cluster = provision(rds, args.stack)
        for attempt in range(3):
            try:
                db = connect(rds, cluster['Endpoint'], cluster['MasterUsername'], timeout=20)
                break
            except (InterfaceError, OSError):
                if attempt == 2:
                    raise RuntimeError('Unable to initialize the Aurora Related Reading cache.') from None
                time.sleep(3)
    with closing(db), closing(db.cursor()) as cursor:
        cursor.execute("""
            DO $$ BEGIN
                CREATE ROLE abhyas_reading LOGIN;
            EXCEPTION WHEN duplicate_object THEN NULL;
            END $$
        """)
        cursor.execute('GRANT rds_iam TO abhyas_reading')
        cursor.execute('''CREATE TABLE IF NOT EXISTS public.chapter_matches (
            slot integer PRIMARY KEY, cache_key text NOT NULL, payload text NOT NULL,
            created timestamptz NOT NULL DEFAULT now())''')
        cursor.execute('GRANT USAGE ON SCHEMA public TO abhyas_reading')
        cursor.execute('GRANT SELECT, INSERT, UPDATE ON public.chapter_matches TO abhyas_reading')
        db.commit()
    print(json.dumps({'hostname': cluster['Endpoint'], 'resource_id': cluster['DbClusterResourceId']}))


if __name__ == '__main__':
    main()
