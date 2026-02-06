# legacy converter
#node svg2mxlibrary -o AREI.xml SVG/*/*.svg

# new approach, requires Python3
python3 ./svg2drawio_library/svg2drawio_library.py ./SVG ./AREI.xml --size 80 --scale-mode fit --title-mode name
