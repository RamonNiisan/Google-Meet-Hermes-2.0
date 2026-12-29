import pytest
from google_meet_plugin import meeting_room as room, meeting_jobs as jobs


class Work:
    model='Luna'
    def switch(self,model):
        self.model=model
        return model


def test_model_needs_trusted_order(tmp_path):
    q=jobs.Jobs(tmp_path)
    try:
        w=room.Wake(duplex=True,owner_pair=True)
        w.runner=Work()
        def send(name,structured=True):
            room.route([(name,'EDI, mude o modelo para Astra','peer',structured)],q,tmp_path,{},set(),w)
        send('Guest');send('Alex Silva',False)
        assert w.runner.model=='Luna'
        send('Alex Silva')
        assert 'astra' in w.runner.model.lower()
        room.route([('Alex Silva','Volte para o Luna','peer',True)],q,tmp_path,{},set(),w)
        assert 'luna' in w.runner.model.lower()
        assert w.notices
    finally:q.close()


def test_private_prompt_no_web():
    assert room.direct_rule('Explique energia solar')==('ask','Explique energia solar',True)
    for text in ('Explique meu CPF','Explique a ata','Explique https://example.org','Explique como acessar arquivos'):
        assert room.direct_rule(text) is None


def test_fallback_channel():
    assert room.chat_permitted(False,True,True,True,False) is False
    assert room.chat_permitted(False,True,True,True,True) is True
    assert room.chat_permitted(False,False,False,True,True) is False
    assert room.chat_permitted(True,True,True,True,True) is False
