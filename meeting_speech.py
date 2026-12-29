"""Optional offline PT-BR speech for already approved room messages only."""
import base64
import os
from pathlib import Path
import shutil
import subprocess
from hermes_constants import get_hermes_home


def synthesize(message):
    # No shell, no SSML, no model or account environment, no saved audio.
    if not message or len(message)>600:
        return None
    env={'LANG':'C.UTF-8'}
    program=shutil.which('espeak-ng')
    options=[]
    if not program:
        root=Path(get_hermes_home())/'meet2'/'espeak-ng'
        program=root/'bin'/'espeak-ng'
        if not program.is_file():
            return None
        data=next((root/'lib').glob('*/espeak-ng-data'),None)
        if not data:
            return None
        lib=data.parent
        env['LD_LIBRARY_PATH']=os.pathsep.join((str(lib),str(lib/'pulseaudio')))
        options=['--path='+str(lib)]
    try:
        result=subprocess.run([program,*options,'-v','pt-br','-s','165','--stdout','--stdin'],
            input=message.encode(),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=4,env=env,check=True)
    except (OSError,subprocess.SubprocessError):
        return None
    audio=result.stdout
    if audio.startswith(b'RIFF') and 44<len(audio)<2_500_000:
        return base64.b64encode(audio).decode('ascii')
    return None
