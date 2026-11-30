import os

# Die Bibliotheken der Gesichtserkennung melden sonst beim Start vieles auf Englisch.
for _name, _value in (("GLOG_minloglevel", "2"), ("TF_CPP_MIN_LOG_LEVEL", "3"), ("OPENCV_LOG_LEVEL", "ERROR")):
    os.environ.setdefault(_name, _value)
