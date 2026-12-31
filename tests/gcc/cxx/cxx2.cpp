// Hello with the stream operators: << chains, >> reads, manipulators.
#include <iostream.h>
using namespace rsx;

int main()
{
    char name[32];
    int n = 0;

    cout << "Name? ";
    cin >> name;
    cout << "Count? ";
    cin >> n;
    cout << "Hello, " << name << "! " << n << " x 2 = " << n * 2 << endl;
    cout << "hex " << hex << n * 2 << dec << " dec " << -n << " long " << 100000L << " " << -70000L << endl;
    return 0;
}
