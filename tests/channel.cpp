#define NOMINMAX
#include "../PoseChannel.h"
#include <iostream>

// Test the production single-read path from a second process. Only the
// numeric mapping opened by the Python unit test is shared.
int main() {
    skeleton::PoseChannel channel;
    uint32_t pid=0;
    uint64_t serial=0;
    if (!(std::cin>>pid>>serial) || !channel.Open(pid,serial)) return 2;
    char op=0;
    while (std::cin>>op && op=='r') {
        skeleton::ik::ArmSample sample{};
        if (!channel.Read(sample) || sample.session!=serial) std::cout<<"skip"<<std::endl;
        else std::cout<<sample.sequence<<' '<<sample.timeMs<<' '<<sample.confidence<<std::endl;
    }
    channel.Close();
    return 0;
}
