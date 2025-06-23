// interpreter.cpp
#include "plancalculus/interpreter.h"
#include <iostream>
#include <unordered_map>
#include <vector>
#include <sstream>
#include <string>
#include <regex>

using namespace std;

unordered_map<string, int> memory;

int evaluate_expression(string expr) {
    for (auto& [var, val] : memory) {
        size_t pos = 0;
        while ((pos = expr.find(var, pos)) != string::npos) {
            expr.replace(pos, var.length(), to_string(val));
            pos += to_string(val).length();
        }
    }
    int result = 0;
    try {
        // Very basic eval (add + only)
        if (expr.find('+') != string::npos) {
            int a, b;
            sscanf(expr.c_str(), "%d + %d", &a, &b);
            result = a + b;
        } else if (expr.find('*') != string::npos) {
            int a, b;
            sscanf(expr.c_str(), "%d * %d", &a, &b);
            result = a * b;
        } else {
            result = stoi(expr);
        }
    } catch (...) {
        result = 0;
    }
    return result;
}

bool evaluate_condition(string cond) {
    // Substitute variables first
    for (auto& [var, val] : memory) {
        size_t pos = 0;
        while ((pos = cond.find(var, pos)) != string::npos) {
            cond.replace(pos, var.length(), to_string(val));
            pos += to_string(val).length();
        }
    }
    
    cond = regex_replace(cond, regex("≤"), "<=");
    int left, right;
    sscanf(cond.c_str(), "%d <= %d", &left, &right);
    return left <= right;
}

void interpret(vector<string>& lines) {
    for (size_t i = 0; i < lines.size(); i++) {
        string line = lines[i];
        if (line.find("WHILE") != string::npos) {
            string cond = line.substr(line.find('(') + 1);
            cond = cond.substr(0, cond.find(')'));

            vector<string> block;
            i++;
            while (i < lines.size() && lines[i].substr(0, 4) == "    ") {
                block.push_back(lines[i].substr(4));
                i++;
            }
            i--; // roll back to reprocess loop correctly

            while (evaluate_condition(cond)) {
                interpret(block);
            }
        } else if (line.find("→") != string::npos) {
            string expr = line.substr(0, line.find("→"));
            string var = line.substr(line.find("→") + 2);
            memory[var] = evaluate_expression(expr);
            cout << "[TRACE] " << var << " = " << memory[var] << endl;
        }
    }
}
