#!/usr/bin/python3
# Parametros
# --target <str>: 
# 	Recurso tipo directorio objetivo para la encriptacion recursiva
#   Si no se especifica, debe solicitarse en tiempo de ejecucion mediante interfaz CLI

# Algoritmo:
# 1. Resolucion de objetivo:
# 	1.1 Resolucion de ruta absoluta
#	1.2 Resolucion de enlace simbolico (si aplica)
# 	1.3 Verifica la existencia del recurso - Debe existir
# 	1.4 Evalua el tipo del recurso - Debe ser una carpeta
#   1.5 Establece la carpeta objetivo

# Importacion de librerias
import argparse