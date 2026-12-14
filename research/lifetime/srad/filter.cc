#include <string>
#include <vector>
#include <unordered_set>
#include <iostream>
#include <sstream>
#include <fstream>
using namespace std;
int main(int argc, char** argv) {
    if (argc != 2) return 1;
    ios::sync_with_stdio(false); cin.tie(nullptr);
    vector<string> stack;
    unordered_set<string> keep;
    string line, kind, module, ref, name, other, path;
    ofstream dict(argv[1]);
    while (getline(cin, line)) {
        if (line.rfind("$scope ",0)==0) {
            istringstream row(line);
            row >> kind >> other >> module;
            stack.push_back(module); path += "." + module;
        } else if (line.rfind("$upscope ",0)==0) {
            path.resize(path.size() - stack.back().size() - 1);
            stack.pop_back();
        } else if (line.rfind("$var ",0)==0 && (path.find(".Scheduler")!=string::npos || path.find(".DataCachev2")!=string::npos || path.find(".dcache")!=string::npos || path.find(".DCache")!=string::npos)) {
            istringstream row(line);
            row >> kind >> other >> other >> ref >> name;
            dict << ref << " " << path << " " << name << "\n";
            keep.insert(ref);
        } else if (line.rfind("$enddefinitions",0)==0) break;
    }
    dict.close();
    while (getline(cin, line)) {
        if (line.empty()) continue;
        if (line[0]=='#') { cout << line << '\n'; continue; }
        size_t pos = line[0]=='b' ? line.rfind(' ')+1 : 1;
        if (keep.count(line.substr(pos))) cout << line << '\n';
    }
}
