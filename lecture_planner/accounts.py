"""Optional Supabase user sessions and version-checked notebook snapshots."""
import os
import json
import threading
from uuid import UUID
import httpx
from .runtime import save

lock=threading.RLock()


def config():
    url=os.getenv('SUPABASE_URL','').rstrip('/')
    key=os.getenv('SUPABASE_PUBLISHABLE_KEY','')
    if not url and not key:
        return None
    if not url.startswith('https://') or not key.startswith('sb_publishable_'):
        raise ValueError('Set HTTPS SUPABASE_URL and sb_publishable_ key together')
    return dict(url=url,key=key)


class Account:
    def __init__(self,settings,authorization):
        if not authorization.startswith('Bearer '):
            raise PermissionError()
        self.headers={'apikey':settings['key'],'Authorization':authorization}
        self.url=settings['url']
        user=self.request('GET','/auth/v1/user')
        self.id=str(UUID(user['id']))

    def request(self,method,path,**options):
        response=httpx.request(method,self.url+path,headers={**self.headers,'Prefer':'return=representation'},
                               timeout=20,**options)
        response.raise_for_status()
        return response.json()

    def restore(self,root):
        from .output import RunResult
        with lock:
            rows=self.request('GET','/rest/v1/lecture_notebooks?select=run_id,version,snapshot')
            for row in rows:
                folder=root/str(UUID(row['run_id']))
                version=folder/'cloud-version.json'
                if version.exists() and json.loads(version.read_text())>=row['version']:
                    continue
                data=RunResult.model_validate(row['snapshot']).model_dump(mode='json')
                if not (folder/'result.json').exists():
                    save(folder/'result.json',data)
                save(folder/'notebook.json',data)
                save(version,row['version'])

    def persist(self,folder,data):
        with lock:
            rid=str(UUID(folder.name))
            file=folder/'cloud-version.json'
            path='/rest/v1/lecture_notebooks'
            if file.exists():
                n=int(json.loads(file.read_text()))
                rows=self.request('PATCH',path+f'?run_id=eq.{rid}&version=eq.{n}',
                                  json={'snapshot':data,'version':n+1})
            else:
                rows=self.request('POST',path,json={'run_id':rid,'snapshot':data})
            if len(rows)!=1:
                raise ValueError('Concurrent notebook change')
            save(folder/'notebook.json',data)
            save(file,rows[0]['version'])
