@echo off
set ASTYLEEXE=c:\bin\astyle.exe
set ASTYLEOPT=-n -Q --options=astyle-cpp-options
%ASTYLEEXE% %ASTYLEOPT% src\*.cpp src\*.h dumpobj\*.cpp testanalyzer\*.cpp testrunner\*.cpp
