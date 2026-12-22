WEBBROWSER:="firefox"

htmldoc:
    cd docs && make html
openhtmldoc:
    {{WEBBROWSER}} docs/_build/html/index.html
