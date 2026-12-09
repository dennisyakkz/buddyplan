"""Checks in the Docker image that the Azure Speech SDK works there (REQ-BE-150): its native library loads,
and it reaches Azure over TLS. With a key that is not valid, Azure must answer 401."""

import sys
import threading

import azure.cognitiveservices.speech as sdk

config = sdk.SpeechConfig(subscription="0" * 32, region="germanywestcentral")
config.speech_recognition_language = "nl-NL"
fmt = sdk.audio.AudioStreamFormat(samples_per_second=16000, bits_per_sample=16, channels=1)
stream = sdk.audio.PushAudioInputStream(fmt)
recognizer = sdk.SpeechRecognizer(speech_config=config, audio_config=sdk.audio.AudioConfig(stream=stream))
sdk.PhraseListGrammar.from_recognizer(recognizer).addPhrase("Fiona")

done = threading.Event()
errors: list[str] = []


def canceled(evt):
    errors.append(evt.cancellation_details.error_details or "")
    done.set()


recognizer.canceled.connect(canceled)
recognizer.session_stopped.connect(lambda _evt: done.set())
recognizer.start_continuous_recognition_async()
stream.write(b"\0" * 32000)
stream.close()
if not done.wait(30):
    sys.exit("No answer from Azure within 30 seconds")
recognizer.stop_continuous_recognition_async().get()
del recognizer, stream
print(errors)
if not any("401" in e for e in errors):
    sys.exit("Expected 401 from Azure")
print("Speech SDK works in the image")
