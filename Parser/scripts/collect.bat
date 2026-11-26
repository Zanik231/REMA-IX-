@echo off
if not "%~1"=="" goto collect_with_args
"%~dp0..\rema.bat" --source ru09 --media

:collect_with_args
"%~dp0..\rema.bat" %*
