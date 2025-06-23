CXX = g++
CXXFLAGS = -std=c++17 -Wall -I../include

interpreter: interpreter.cpp
	$(CXX) $(CXXFLAGS) interpreter.cpp -o interpreter
