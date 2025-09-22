%DAS光栅解调和分布式单模光纤解调结合版本2,使用type参数分辨
%此版本直接使用采集卡相位幅值进行计算
%此版本弱栅和分布式均为获取2560条数据,数据处理为Phase_unwrap_change后,再拆分为512条一组计算短时能量、频谱等
%单点波形处理时直接使用Phase_unwrap_change进行滤波处理

%包含以下功能模拟：
%1）弱栅相位和幅值数据读取
%2）弱栅寻峰算法
%3）弱栅寻峰峰值评价算法
%4）分布式相位和幅值数据读取
%5）分布式空间优选算法
%6）相位差分解卷方案
%7）相干衰落数据处理算法
%8）数据拆分后幅值图,短时能量图,瀑布图,频谱图计算和画图
%9）单点波形滤波算法,使用延拓+双向滤波方案
%10）事件上报算法,使用INT（阈值次数时间）方案
%11）断纤判断算法

%0324，解决弱栅去掉无效数据时，调用断纤算法结果变量的问题，改为调用fading_sign_2
%0324，未接光纤数据测试，对于弱光栅寻到1个locals，后被去掉locals数组为空
%0324，未接光纤数据测试，对于分布式相干衰落阈值计算过小，全都不认为是相干衰落，数据按照以往情况出现下沉峰后全部过高。

%0401，分布式增加逻辑，在扫描时选取有效段，后续所有计算都基于这个有效段
%0401，分布式判断相干衰落可能存在bug，数据点数小于20，计算会有问题

%0507，去掉IQ解调部分无用代码
%0507，upload_data_rate代替Sampling_rate，代表分频数，data_len利用upload_data_rate*0.1实现
%0507，分布式阈值基地变为（200-300）/分频数再取整
%0507，使用相位率计算
%0528，解分布式的不连续bug

%0610，相位输出由相位率换算，画图数据源根据设置选择相位或者相位率

clc;clear all;close all

%% 预设参数

%设置给采集卡
%int pcie7820_set_trig_dir = 1;                     %输出触发脉冲
%int pcie7820_set_scan_rate = 1000;                 %脉冲重频
%int pcie7820_set_pusle_width = 20;                 %脉宽
%int upload_ch_num = 4;                             %上传双通道数据（通道0的相位和幅值，通道1的相位和幅值，具体参考接口函数文档）
%upload_data_src = 3;                               %上传相位和幅值数据
%upload_data_rate = 2;                              %设置上传速率,即采样率2代表500MSps
%int pcie7820_set_points_num_per_scan = 2048;       %每次触发采集点数,根据实际光纤长度确认
%int pcie7820_set_center_freq = 200000000;          %AOM移频&原始数据频率
%int pcie7820_read_data_point_num_per_ch = 2560     %每次读取多少条数据

%基础参数
type = 2;                       %1代表弱栅模式,2代表单模光纤模式                                            ***调试工具可调参数,对应不同光纤类型,可按通道设置***
Phase_integral = 1;             %0代表相位率,1代表积分相位                                                  ***调试工具可调参数***===================================================================0610新增，用变量区分目前模式
N = 4096;                       %单脉冲采集点数   int pcie7820_set_points_num_per_scan                     ***调试工具可调参数***
n = 2560;                       %数据条数（以2560条作为一组采集）   nt pcie7820_read_data_point_num_per_ch  ***调试工具可调参数***
fs = 2000;                      %脉冲重频   int pcie7820_set_scan_rate	                                   ***调试工具可调参数***
upload_data_rate = 2;           %上传数据速率   upload_data_rate                                           ***调试工具可调参数***
AOM_rate = 200*10^6;            %AOM移频   int pcie7820_set_center_freq
unwrap_threshold = 17/18*pi;    %解卷绕阈值                                                                ***调试工具可调参数***

%分布式额外参数
data_len = upload_data_rate*0.1;            %数据点间距，与采样率有关
m = 15;                                     %优选法分组长度                                                ***调试工具可调参数***

%寻峰算法参数
finpeaks_threshold = 1000;                  %寻峰阈值                                                      ***调试工具可调参数***
FBG_length = 3;                             %FBG间距                                                       ***调试工具可调参数***
FBG_length_point = round(FBG_length/data_len);     %理论栅距点数

%信号计算参数
nn = 512;                       %短时能量用于计算的条数                                                     ***调试工具可调参数***
f1 = 2;                         %短时能量频率范围下限                                                       ***调试工具可调参数***
if f1 < fs/nn
    f1 = ceil(fs/nn);           %输入界面限制f1必须为整数，且最小值为ceil(fs/nn)
end
f2 = 500;                       %短时能量频率范围上限                                                       ***调试工具可调参数***
if f2 > fs/2
    f2 = fs/2;                  %输入界面限制f2必须为整数，且最大值为fs/2
end
waterfall_max = 0.2;            %限制短时能量直方图,瀑布图最大值                                             ***调试工具可调参数***
waterfall_length = 10;          %这里假设瀑布图时间轴最多10条
spectrum_max = 0.2;             %限制频谱图最大值                                                           ***调试工具可调参数***
load HP_1000_01_2_40dB          %load振动信号滤波器                                                         ***调试工具可设置滤波器***
[d,c] = tf(HP_1000_01_2_40dB);  %转换为转移函数
d_order = size(d,2);            %滤波器阶数
p_level = 300;                  %线性预测阶数,用于滤波拼接

%事件报警参数，即在事件周期t内,超过阈值i的事件次数超过n次,则输出事件（样例）
Event_i = 0.02;                 %事件阈值
Event_n = 3;                    %事件次数                                                                   ***调试工具可调参数***
Event_t = 2;                    %事件周期,单位为s                                                            ***调试工具可调参数***
if Event_n > 2*Event_t          %判断设置合理性
    error('事件报警参数不合理。');
end
Event = [];                     %预先设置事件统计数据集

%Matlab读取数据参数
[filename,pathname] = uigetfile('*.*','select a file');     %选择一个数据
file_string = fullfile(pathname,filename);                  %获得数据名
fid = fopen(file_string,'rb');                              %只读打开数据
% fid = fopen('D:\PCIe-7820\Demo\PCIe_7820_IQ_Dem_dll_ver\save_data2\New_G652D_1k_20ns_4096_Raw.bin','rb');%直接打开数据


%% 寻峰算法过程
%软件使用时,设置好设备参数和阈值后,刷新数据
%读取n条数据,解幅值曲线,累加平均获得低噪声幅值曲线
%计算获得波峰位置,画幅值曲线,画波峰位置
%调试人员观察寻峰位置是否准确,不准确则可以再次刷新再看,准确则确定,保存寻峰位置

%如果弱栅模式,则进行寻峰
if type == 1
    keepRunning = 'y';%预设重复运行参数
    while strcmpi(keepRunning, 'y')
        close(figure(1));
        
        %取相位和幅值数据单通道
        data_PhAm = fread(fid,[N*2 n],'int16');%N空间长度,每次读n条数
        Phase = data_PhAm(1:2:end,:)./25735*pi;%取相位数据
        Amplitude = data_PhAm(2:2:end,:);%取幅值数据
        
        %         %取相位和幅值数据双通道
        %         data_PhAm = fread(fid,[N*4 n],'int16');%N空间长度,每次读n条数
        %         Phase1 = data_PhAm(1:4:end,:)./25735*pi;%取相位数据
        %         Amplitude1 = data_PhAm(2:4:end,:);%取幅值数据
        %         Phase2 = data_PhAm(3:4:end,:)./25735*pi;%取相位数据
        %         Amplitude2 = data_PhAm(4:4:end,:);%取幅值数据
        
        %         %取IQ
        %         data_IQ = fread(fid,[N*2 n],'int16');%N空间长度,每次读n条数
        %         LPF_I = data_IQ(1:2:end,:);%取I数据
        %         LPF_Q = data_IQ(2:2:end,:);%取Q数据
        %         Phase = atan2(LPF_Q,LPF_I);%解相位
        %         Amplitude = sqrt(LPF_I.^2 + LPF_Q.^2);%解幅值
        
        %         %取原始数据
        %         data_original = fread(fid,[N n],'int16');%寻峰算法读取数据
        %         Amplitude = zeros(N,n);%预申请内存空间
        %         Phase = zeros(N,n);%预申请内存空间
        %         for i = 1:n
        %             LPF_I = filter(b,a,data_original(:,i).*cxx);%乘cos(wt)低通滤波
        %             LPF_Q = filter(b,a,data_original(:,i).*sxx);%乘sin(wt)低通滤波
        %             Phase(:,i) = atan2(LPF_Q,LPF_I);%解相位
        %             Amplitude(:,i) = sqrt(LPF_I.^2 + LPF_Q.^2);%解幅值
        %         end
        
        %寻峰算法
        Amplitude_mean = mean(Amplitude,2);%幅值数据累加平均
        Amplitude_change = Amplitude_mean;
        Amplitude_change(Amplitude_change<finpeaks_threshold) = finpeaks_threshold;%小于阈值数据直接等于阈值,忽略这些数据
        locals = find(diff(sign(diff(Amplitude_change)))<0)+1; %找波峰位置
        locals(1) = [];locals(end) = [];%去掉首末两个local，因为其较大可能是首末端菲涅尔反射引起
        
        %位置过滤
        locals_diff = diff(locals);%求所有峰值位置间距
        locals_wrong = find(locals_diff < FBG_length_point/2)+1;%如果间距小于1/2合理间距,则认为是错误,并输出错点
        locals(locals_wrong) = [];%删除这些错误点,此处仅对错误进行删除,而对过大间距暂不处理,有可能是刻栅问题,应支持手动处理
        peaks = Amplitude_change(locals);%获取波峰数值
        
        %刷新画图
        figure(1);set(gcf,'position',[400,300,1200,600]);%预设画布编号和位置
        plot(Amplitude_mean);%画幅值曲线图
        text(locals+.02,peaks,num2str((1:numel(peaks))'));%图上做标记
        title('幅值峰值图');xlabel('采样点');ylabel('幅值');xlim([0 N]);%图名,图例等
        hold on
        x = [1 N];y = [finpeaks_threshold finpeaks_threshold];plot(x, y, '--k');%画阈值线,虚线&黑色
        
        %寻峰质量评价函数
        %点差评价,即（末端-首端）/理论间距 = 理论点数,实际点数/理论点数获取比例1,无论正负偏离都会影响百分比
        locals_less = size(locals,1)/round((locals(end) - locals(1))/FBG_length_point);
        locals_count = 1 - abs(locals_less - 1);
        %偏移评价,实际间隔小于等于理论间隔20%的认为其偏移合理,获取比例2
        locals_offset = abs((locals_diff./(round(locals_diff/FBG_length_point))) - FBG_length_point);%求偏移值绝对值
        locals_offset_proportion = size(find(locals_offset <= FBG_length_point*0.2),1)/size(locals_diff,1);%求偏移不超过20%的比例
        %低值评价,如果有离群小值则按数量获取比例3
        if size(peaks,1) > 10
            peaks_sort = sort(peaks);%排列
            peaks_sort_value = 0.2*mean(peaks_sort(end-7:end-3));%去掉3个最大值后求平均值的20%作为阈值
            peaks_min_proportion = 1 - size(find(peaks < peaks_sort_value),1)/(size(peaks,1));%求没超过阈值的比例
        else
            peaks_min_proportion = 1;%峰<=10的情况忽略比例3计算
        end
        %比例1*比例2*比例3,即为评价函数输出
        local_evaluate = round(locals_count * locals_offset_proportion * peaks_min_proportion * 100,1);
        
        %交互
        disp(['寻峰质量', num2str(local_evaluate),'%']);
        keepRunning = input('是否继续寻峰？(y/n) ', 's');%继续运行就再读数据再寻一次
        keepRunning = lower(keepRunning);%统一转换为小写,以便比较
        
    end
    save('build_locals.mat', 'locals');%将峰值位置存储
    
    %如果是分布式模式，则选取有效数据
else
    %取相位和幅值数据单通道
    data_PhAm = fread(fid,[N*2 n],'int16');%N空间长度,每次读n条数
    Phase = data_PhAm(1:2:end,:)./25735*pi;%取相位数据
    Amplitude = data_PhAm(2:2:end,:);%取幅值数据
    
    %根据断纤算法确定有效数据分区起止点
    Amplitude_mean = mean(Amplitude,2);%幅值数据累加平均
    cut_value = 10*mean(Amplitude_mean(round(200/upload_data_rate):round(300/upload_data_rate)));%取前面一段噪声作为阈值基底，阈值提取范围自适应分频
    for i = size(Amplitude_mean,1):-1:1%从后向前寻找
        if Amplitude_mean(i,1) >= cut_value%当数据大于阈值
            cut_index_be = i;%光纤位置
            break
        end
    end
    for i = 1:1:size(Amplitude_mean,1)%从前向后寻找
        if Amplitude_mean(i,1) >= cut_value%当数据大于阈值
            cut_index_for = i;%光纤位置
            break
        end
    end
    %起止点应在图中画出并在右侧可以手动修改
end
where = input('输入振动位置(弱栅栅点或分布式米标)：');%输入想看的振动点位


%% 连续数据解调
%连续读取n组数据模拟解调过程
figure(2);set(gcf,'Position',[30,300,600,600]);%预设画布编号和位置
figure(3);set(gcf,'Position',[660,300,600,600]);%预设画布编号和位置
figure(4);set(gcf,'Position',[1290,300,600,600]);%预设画布编号和位置
figure(5);set(gcf,'Position',[1920,300,600,600]);%预设画布编号和位置


%% 弱栅模式解调算法以及画图
if type == 1
    close(figure(1));%关闭寻峰图
    load build_locals %获取上一节寻峰算法保存的位置表
    
    for z = 1:4 %模拟仿真4组数据
        
        %取相位和幅值数据
        data_PhAm = fread(fid,[N*2 n],'int16');%N空间长度,每次读n条数
        Phase = data_PhAm(1:2:end,:)./25735*pi;%取相位数据
        Amplitude = data_PhAm(2:2:end,:);%取幅值数据
        
        %         %取相位和幅值数据双通道
        %         data_PhAm = fread(fid,[N*4 n],'int16');%N空间长度,每次读n条数
        %         Phase1 = data_PhAm(1:4:end,:)./25735*pi;%取相位数据
        %         Amplitude1 = data_PhAm(2:4:end,:);%取幅值数据
        %         Phase2 = data_PhAm(3:4:end,:)./25735*pi;%取相位数据
        %         Amplitude2 = data_PhAm(4:4:end,:);%取幅值数据
        
        %         %取IQ
        %         data_IQ = fread(fid,[N*2 n],'int16');%N空间长度,每次读n条数
        %         LPF_I = data_IQ(1:2:end,:);%取I数据
        %         LPF_Q = data_IQ(2:2:end,:);%取Q数据
        %         Phase = atan2(LPF_Q,LPF_I);%解相位
        %         Amplitude = sqrt(LPF_I.^2 + LPF_Q.^2);%解幅值
        
        %         %取原始数据栅
        %         data_original = fread(fid,[N n],'int16');%寻峰算法读取数据
        %         Amplitude = zeros(N,n);%预申请内存空间
        %         Phase = zeros(N,n);%预申请内存空间
        %         for i = 1:n
        %             LPF_I = filter(b,a,data_original(:,i).*cxx);%乘cos(wt)低通滤波
        %             LPF_Q = filter(b,a,data_original(:,i).*sxx);%乘sin(wt)低通滤波
        %             Phase(:,i) = atan2(LPF_Q,LPF_I);%解相位
        %             Amplitude(:,i) = sqrt(LPF_I.^2 + LPF_Q.^2);%解幅值
        %         end
        
        Amplitude_mean = mean(Amplitude,2);%幅值数据累加平均
        peaks = Amplitude_mean(locals);%获取峰值
        decline_threshold = 0.15*max(Amplitude_mean);%相干衰落判定阈值修改为数据最大值的10%
        group_decline = find(peaks < decline_threshold);%根据幅值曲线和衰落阈值找到相干衰落点,可能有多个
        
        %         %简易断纤算法,弱栅
        %         cut_value = 10*mean(Amplitude_mean(100:150));
        %         for i = size(Amplitude_mean,1):-1:1%从后向前寻找
        %             if Amplitude_mean(i,1) >= cut_value%当数据大于阈值
        %                 cut_index_be = i;%光纤位置
        %                 break
        %             end
        %         end
        %         for i = 1:1:size(Amplitude_mean,1)%从前向后寻找
        %             if Amplitude_mean(i,1) >= cut_value%当数据大于阈值
        %                 cut_index_for = i;%光纤位置
        %                 break
        %             end
        %         end
        %         if z == 1
        %             cut_index_be_save = cut_index_be;%第一轮得到的光纤终点保存
        %             cut_index_for_save = cut_index_for;%第一轮得到的光纤起点保存
        %             cut_fiber_length = (cut_index_be - cut_index_for)*data_len;%光纤初始长度
        %         else
        %             if cut_index_be_save - cut_index_be > 3*FBG_length_point
        %                 cut_where = (cut_index_be - cut_index_for)*data_len;%如果光纤终点变小了超过3倍栅距，认为发生断纤，计算此时光纤长度
        %                 if cut_where <= 3*FBG_length_point*data_len
        %                     disp(['断纤故障，断纤位置', num2str(0),'m']);%长度过短时，报0m断纤
        %                 else
        %                     disp(['断纤故障，断纤位置',num2str(cut_where),'m']);%报实际断纤米数
        %                 end
        %             end
        %         end
        
        %差分
        Phase_diff = zeros(size(locals,1)-1,n);%预申请内存空间
        for i = 1:size(locals,1)-1
            Phase_diff(i,:) = Phase(locals(i+1),:) - Phase(locals(i),:);%临近栅差分
        end
        Phase_diff = Phase_diff';%转置
        
        %解卷,此处需要注意的是,上一组最后1条和下一组第1条数据之间也需要解卷
        %解卷,此处需要注意的是,以n条数据作为一组解卷,但上一组最后1条和下一组第1条数据之间也需要解卷
        if z == 1
            Phase_unwrap = unwrap(Phase_diff,unwrap_threshold);%第一组n条相位正常解卷绕，使用解卷阈值
            Phase_unwrap_ratio = diff(Phase_unwrap);%第一组求相位率，求导后数据会变短
            Phase_unwrap_ratio(2:end+1,:) = Phase_unwrap_ratio;%数据后移，为了前一行加0
            Phase_unwrap_ratio(1,:) = 0;%为保证数据长度相同，前面加一行0
        else
            Phase_unwrap = unwrap([Phase_unwrap(end,:);Phase_diff],unwrap_threshold);%后续组带前组最后一条一起解卷，使用解卷阈值
            Phase_unwrap_ratio = diff(Phase_unwrap);%后续组带前组最后一条一起求相位率
        end
        N_diff = size(Phase_unwrap_ratio,2);%有效栅点数
        
        %相干衰落数据消除
        Phase_unwrap_change = Phase_unwrap_ratio;%改用相位率处理
        fading_sign = ones(size(peaks,1),1);%预生成sign数组
        fading_sign(group_decline) = 0;%sign数组，相干衰落位置为0，正常位置为1
        fading_sign_2 = [1;fading_sign];
        fading_sign_2(end) = [];
        fading_sign_2(group_decline) =0;
        fading_sign_2(1) = [];%以上步骤为获取到相干衰落实际影响的数据，1影响1,end影响end-1，n影响n和n-1
        fading_distance = (1:N_diff)'.*fading_sign_2;%获取有效数据的序号
        fading_distance(all(fading_distance == 0,2)) = 2^16;%无效数据序号置于65536（因为计算距离，所以无效数据序号设置巨大值）
        for i = 1:N_diff
            if fading_sign_2(i) == 0%选到衰落数据
                [~,index] = min(abs(fading_distance-i));%计算正确数据和衰落数据的距离，得到最小的正确数据位置
                Phase_unwrap_change(:,i) = Phase_unwrap_ratio(:,index);%衰落数据等于最近的正确数据改用相位率处理
            end
        end
        
%         Phase_unwrap_change_all((z-1)*n+1:z*n,:) = Phase_unwrap_change;%时空画图用
        
        %若存储相位数据，则将相位率积分回去=======================================================================================================%0610新增，将相位率积分回相位，用于存储相位
        if Phase_integral == 1
            if z == 1
                Phase_unwrap_integral(1,:) = Phase_unwrap_change(1,:);%1不变
                for i = 2:n
                    Phase_unwrap_integral(i,:) = Phase_unwrap_integral(i-1,:) + Phase_unwrap_change(i,:);%第2个开始积分
                end
            else
                Phase_unwrap_integral(1,:) = Phase_unwrap_integral(end,:) + Phase_unwrap_change(1,:);%1为上一组最后一个+相位率1
                for i = 2:n
                    Phase_unwrap_integral(i,:) = Phase_unwrap_integral(i-1,:) + Phase_unwrap_change(i,:);%第2个开始积分
                end
            end
        end%====================================================================================================================================%0610新增，将相位率积分回相位，用于存储相位
        
%         Phase_unwrap_integral_all((z-1)*n+1:z*n,:) = Phase_unwrap_integral;%时空画图用
        
        %拆成多个nn条进行画图计算
        for q = 1:n/nn
            
            if Phase_integral == 1%=============================================================================================================%0610新增，画图数据来源
                Phase_choose = Phase_unwrap_integral((q-1)*nn+1:q*nn,:);%获取独立的nn条数据，相位模式用相位画图
            else
                Phase_choose = Phase_unwrap_change((q-1)*nn+1:q*nn,:);%获取独立的nn条数据，相位率模式用相位率画图
            end%================================================================================================================================%0610新增，画图数据来源
            
            %短时能量计算
            f_start = floor(((f1/fs)*nn+1));%对应的实际开始点
            f_end = floor(((f2/fs)*nn+1));%对应的实际结束点
            f_data = abs(fft(Phase_choose(1:nn,:)));%求短时能量fft
            f_data_sum = sum(f_data(f_start:f_end,:)/(f_end - f_start)/nn);%归一化求和
            
            %瀑布图计算
            waterfall_count = (z-1)*n/nn + q;%瀑布图数据计数
            if waterfall_count <= waterfall_length %如果小于最大组数就存
                f_data_sum_all(waterfall_count,:) = f_data_sum;%存储所有数据
                f_data_sum_all(waterfall_count+1,:) = f_data_sum;%由于matlab三维画图问题,最新的一条在下边界会不显示,且有时间对应偏差,因此最新的数据存两条,有一条专门不显示来补偿时间偏差
                waterfall_z = flip(f_data_sum_all,1);%瀑布图最新一条在最前面,需要翻转
            else
                f_data_sum_all(waterfall_length+1,:) = f_data_sum;%存储超过需求的条数据
                f_data_sum_all(waterfall_length+2,:) = f_data_sum;%由于时间偏差问题,新的存两条
                f_data_sum_all(1,:) = [];%删除最开始的一条
                waterfall_z = flip(f_data_sum_all,1);%瀑布图最新一条在最前面,需要翻转
            end
            waterfall_x = repmat(1:N_diff,[size(waterfall_z,1),1]);%三维图x轴
            waterfall_y = repmat(nn/fs*(0:size(waterfall_z,1)-1),[N_diff,1])';%三维图y轴
            waterfall_z(waterfall_z>waterfall_max) = waterfall_max;%所有大于最大值的数设置为最大值,避免空腔
            
            %频谱计算
            spectrum_z = zeros(N_diff,nn/2+1);%预申请内存空间
            for j = 1:N_diff
                FTA = abs(fft(Phase_choose(1:nn,j))/nn);%fft
                FTA1 = FTA(1:nn/2+1);%取单点有效频谱
                FTA1(2:end-1) = 2*FTA1(2:end-1);%还原真实幅值
                spectrum_z(j,:) = FTA1;%三维图Z轴
            end
            spectrum_x = repmat(1:N_diff,[size(FTA1,1),1])';%三维图x轴
            spectrum_y = repmat(fs*(0:(nn/2))/nn,[N_diff,1]);%三维图y轴
            spectrum_z(spectrum_z>spectrum_max) = spectrum_max;%所有大于最大值的数设置为最大值,避免空腔
            
            %画图1-1,幅值图
            figure(2);
            subplot(2,1,1);cla;plot(Amplitude_mean);%寻峰画图
            text(locals+.02,peaks,num2str((1:numel(peaks))'));%图上做标记
            title(['幅值峰值图' num2str(q)]);xlabel('采样点');ylabel('幅值');xlim([0 N ]);
            hold on
            x = [1 N];y = [finpeaks_threshold finpeaks_threshold];plot(x, y, '--k');%画阈值虚线
            
            %画图1-2,短时能量直方图
            subplot(2,1,2);bar(f_data_sum);%画柱状图
            title(['短时能量图' num2str(q)]);xlabel('光栅编号');ylabel('振动强度');axis([0 N_diff 0 waterfall_max]);
            
            %画图2-1,瀑布图
            figure(3);
            subplot(2,1,1);surf(waterfall_x,waterfall_y,waterfall_z);%画图
            axis([0 N_diff+2 0 waterfall_length*nn/fs 0 waterfall_max]);%范围
            caxis([0 waterfall_max]);%高度范围
            colormap(jet);%颜色方案
            title(['瀑布图' num2str(waterfall_count)]);view(0,90);xlabel('光栅编号');ylabel('时间');
            shading flat%去掉网格线
            shading interp%曲线颜色均匀过度
            cmap = colorbar;%显示colorbar
            
            %画图2-2,频谱三维图
            subplot(2,1,2);surf(spectrum_x,spectrum_y,spectrum_z);%画图
            axis([0 N_diff 0 fs/2 0 1]);%范围
            caxis([0 spectrum_max]);%高度范围
            colormap(jet);%颜色方案
            title(['频谱图' num2str(waterfall_count)]);view(0,90);xlabel('光栅编号');ylabel('频率分布');
            shading flat%去掉网格线
            shading interp%曲线颜色均匀过度
            cmap = colorbar;%显示colorbar
            
            pause(0.2);
        end
        
        %选择的单点进行滤波画图
        figure(4);
        if Phase_integral == 1%===========================================================================================================================0610新增，画图数据来源
            audio_original = Phase_unwrap_integral(:,where);%取单点波形，相位模式用相位画波形图
        else
            audio_original = Phase_unwrap_change(:,where);%取单点波形，相位率模式用相位率画波形图
        end%==============================================================================================================================================0610新增，画图数据来源
        t = n/fs*((z-1)*n+1:z*n)/n;%x轴转为时间单位
        
        %前向后向各线性预测d个数据并拼接,线性预测阶数p_level = 300（目前测试300够用）
        ar = arburg(audio_original,p_level);%线性预测系数
        back_s = audio_original(n-p_level+1:n);%准备后向预测的引子,与p_level有关
        for i = 1:d_order
            back_s(p_level+i)=0;%预制第301个数
            for k = 1:p_level
                back_s(p_level+i) = back_s(p_level+i) - back_s(p_level+i-k) * ar(k+1);%乘系数迭代
            end
        end
        audio_back = back_s(p_level+1:p_level+d_order);%获得后向预测数据
        
        for_s = [zeros(d_order,1); audio_original(1:p_level)];%准备前向预测的引子,与p有关
        for i = 1:d_order
            for k = 1:p_level
                for_s(d_order+1-i)=for_s(d_order+1-i)-for_s(d_order+1-i+k) * ar(k+1);%乘系数迭代
            end
            for_s(d_order+1-i)=real(for_s(d_order+1-i));
        end
        audio_for = for_s(1:d_order);%获得前向预测数据
        audio_change = [audio_for;audio_original;audio_back];%数据拼接
        
        %双向滤波
        audio_filtfilt = filtfilt(d, c, audio_change);%滤波
        audio_filtfilt(1:size(d,2)) = [];%多余部分去除
        audio_filtfilt(end-size(d,2)+1:end) = [];%多余部分去除
        if t~= 1/fs%如果不是第一组的话,补充下一组首点和上一组末点之间的画图
            plot([t(1)-1/fs t(1)],[audio_filtfilt_save audio_filtfilt(1)]);
        end
        
        %画图3-1,某点位时域波形
        subplot(2,1,1);
        plot(t,audio_filtfilt, '-b');
        title('原始信号/filtfilt滤波');xlabel('时间 (秒)');ylabel('幅值');legend(['点位' num2str(where)]);
        hold on
        audio_filtfilt_save = audio_filtfilt(end);%解决分别画图不连续的问题
        
        %频谱分析
        window = hamming(size(audio_original,1));%汉明窗
        FTA = abs(fft(audio_original.*window)/(n));%fft
        FTA1 = FTA(1:(n)/2+1);%取有效部分
        FTA1(2:end-1) = 2*FTA1(2:end-1);%取正确幅值
        FTA1_log = 10*log(FTA1);%对数化
        f = fs*(0:((n)/2))/(n);%x轴转为频率单位
        
        %画图3-2,某点位频域波形
        subplot(2,1,2);plot(f,FTA1_log);title('波形频谱分析');grid on
        axis([0 fs/2 -100 20]);xlabel('频率（Hz）');ylabel('幅值');legend(['点位' num2str(where)]);
        
        %         %事件上报算法样例
        %         Event(size(Event,1)+1,:) = sign(f_data_sum > Event_i);%符号化
        %         if size(Event,1) == Event_t*2
        %             Event_sum = sum(Event,1);%求和
        %             Event_where = find(Event_sum >= Event_n);%统计报警数量，上报报警位置
        %             if size(Event_where) ~= 0
        %                 disp(['报警事件位置：', num2str(Event_where)]);
        %                 Event = [];
        %             else
        %                 Event(1,:) = [];
        %             end
        %         end
        
        pause(0.2);
    end
    
    
    
    
    
    
    
else
    %% 分布式解调算法以及画图
    for z = 1:4
        
        %取相位和幅值数据
        data_PhAm = fread(fid,[N*2 n],'int16');%N空间长度,每次读n条数
        Phase = data_PhAm(1:2:end,:)./25735*pi;%取相位数据
        Amplitude = data_PhAm(2:2:end,:);%取幅值数据
        
        Phase = Phase(cut_index_for:cut_index_be,:);%根据扫描时的找到的范围提取数据有效范围
        Amplitude = Amplitude(cut_index_for:cut_index_be,:);%根据扫描时的找到的范围提取数据有效范围
        N_choose = floor(size(Phase,1)/m)*m;%分布式优选要求除尽,在最大除尽情况下将多余数据抛掉
        N_diff = N_choose/m;%有效道数
        
        %         %取相位和幅值数据双通道
        %         data_PhAm = fread(fid,[N*4 n],'int16');%N空间长度,每次读n条数
        %         Phase1 = data_PhAm(1:4:end,:)./25735*pi;%取相位数据
        %         Amplitude1 = data_PhAm(2:4:end,:);%取幅值数据
        %         Phase2 = data_PhAm(3:4:end,:)./25735*pi;%取相位数据
        %         Amplitude2 = data_PhAm(4:4:end,:);%取幅值数据
        
        %         %取IQ
        %         data_IQ = fread(fid,[N*2 n],'int16');%N空间长度,每次读n条数
        %         LPF_I = data_IQ(1:2:end,:);%取I数据
        %         LPF_Q = data_IQ(2:2:end,:);%取Q数据
        %         Phase = atan2(LPF_Q,LPF_I);%解相位
        %         Amplitude = sqrt(LPF_I.^2 + LPF_Q.^2);%解幅值
        
        %         %取原始数据
        %         data_original = fread(fid,[N n],'int16');%寻峰算法读取数据
        %         Amplitude = zeros(N,n);%预申请内存空间
        %         Phase = zeros(N,n);%预申请内存空间
        %         for i = 1:n
        %             LPF_I = filter(b,a,data_original(:,i).*cxx);%乘cos(wt)低通滤波
        %             LPF_Q = filter(b,a,data_original(:,i).*sxx);%乘sin(wt)低通滤波
        %             Phase(:,i) = atan2(LPF_Q,LPF_I);%解相位
        %             Amplitude(:,i) = sqrt(LPF_I.^2 + LPF_Q.^2);%解幅值
        %         end
        
        Amplitude_mean = mean(Amplitude,2);%幅值数据累加平均
        %         %简易断纤算法，分布式
        %         cut_value = 10*mean(Amplitude_mean(100:150));
        %         for i = size(Amplitude_mean,1):-1:1%从后向前寻找
        %             if Amplitude_mean(i,1) >= cut_value%当数据大于阈值
        %                 cut_index_be = i;%光纤位置
        %                 break
        %             end
        %         end
        %         for i = 1:1:size(Amplitude_mean,1)%从前向后寻找
        %             if Amplitude_mean(i,1) >= cut_value%当数据大于阈值
        %                 cut_index_for = i;%光纤位置
        %                 break
        %             end
        %         end
        %         if z == 1
        %             cut_index_be_save = cut_index_be;%第一轮得到的光纤终点保存
        %             cut_index_for_save = cut_index_for;%第一轮得到的光纤起点保存
        %             cut_fiber_length = (cut_index_be - cut_index_for)*data_len;%光纤初始长度
        %         else
        %             if cut_index_be_save - cut_index_be > 3*m
        %                 cut_where = (cut_index_be - cut_index_for)*data_len;%如果光纤终点变小了超过3倍分组长度，认为发生断纤，计算此时光纤长度
        %                 if cut_where <= (3*m)*data_len
        %                     disp(['断纤故障，断纤位置', num2str(0),'m']);%长度过短时，报0m断纤
        %                 else
        %                     disp(['断纤故障，断纤位置',num2str(cut_where),'m']);%报实际断纤米数
        %                 end
        %             end
        %         end
        
        %旋转矢量法
        Phase = Phase';%数据转置预处理
        Amplitude = Amplitude';%数据转置预处理
        if z == 1
            Phase0 = Phase(1,:);%如果是第1条，获取初相位
        else
            Phase0 = Phase0_save;%如果不是第1条，获取保存的上一组最后一条
        end
        Phase1 = Phase - Phase0;%所有相位减初相位
        rc1 = Amplitude.* exp(1i * Phase1);%希尔伯特逆运算
        rc2 = zeros(n,N_choose/m);%预生成数组
        for i = 1:N_choose/m
            rc2(:,i) = sum(rc1(:,(i-1)*m+1:i*m),2); %空间上每m个值作为一段，每段合为一列
        end
        Phase2 = angle(rc2);%计算去相干衰落相位
        Amplitude2 = abs(rc2);%计算去相干衰落幅值
        Phase0_save = Phase(n,:);%保留最后一条作为初相位
        Amplitude2_min = min(Amplitude2);%求幅值曲线最小值，用来锚定相干衰落位置
        if size(Amplitude2_min,2) >= 50
            Amplitude_sort = sort(Amplitude2_min);%排序选出来
            Amplitude_sort(end-19:end) = [];%去掉最大的20个值
            decline_threshold2 = 0.02*max(Amplitude_sort);%去掉部分最大值后的2%作为阈值
        else
            decline_threshold2 = 1000;%以1000作为阈值，常规数据极大值在40000左右
        end
        group_decline = find(Amplitude2_min < decline_threshold2);%根据幅值曲线找到相干衰落点,可能有多个
        
        %间隔差分
        Phase_diff_original = zeros(n,N_choose/m);
        for i = 1:size(Phase2,2)-2
            Phase_diff_original(:,i) = Phase2(:,i+2) - Phase2(:,i);%间隔差分
        end
        
        %解bug
        if z == 1
            Phase_diff = Phase_diff_original;
        else
            Phase_diff = angle(exp(1i*Phase_diff_original) .* repmat(exp(1i*Phase_gap),n,1));%旋转矢量复算,使相位连续
        end
        Phase_gap = Phase_diff(n,:);%获取数据块最后一帧相位数据
        
        %解卷,此处需要注意的是,以n条数据作为一组解卷,但上一组最后1条和下一组第1条数据之间也需要解卷
        if z == 1
            Phase_unwrap = unwrap(Phase_diff,unwrap_threshold);%第一组n条相位正常解卷绕
            Phase_unwrap_ratio = diff(Phase_unwrap);%第一组求相位率
            Phase_unwrap_ratio(2:end+1,:) = Phase_unwrap_ratio;%数据后移，为了前一行加0
            Phase_unwrap_ratio(1,:) = 0;%为保证数据长度相同，前面加一行0
        else
            Phase_unwrap = unwrap([Phase_unwrap(end,:);Phase_diff],unwrap_threshold);%后面每一组相位解卷绕带前一组最后一条一起,避免数据块间没有解卷
            Phase_unwrap_ratio = diff(Phase_unwrap);%求相位率
        end
        
        %相干衰落数据消除
        Phase_unwrap_change = Phase_unwrap_ratio;%改用相位率处理
        fading_sign = ones(N_choose/m,1);%预生成sign数组
        fading_sign(group_decline) = 0;%sign数组，相干衰落位置为0，正常位置为1
        fading_sign_2 = [1;1;fading_sign];
        fading_sign_2(end-1:end) = [];
        fading_sign_2(group_decline) =0;
        fading_sign_2(1:2) = [];%以上步骤为获取到相干衰落实际影响的数据，1影响1,2影响2,end影响end-2，n影响n和n-2
        fading_distance = (1:N_choose/m-2)'.*fading_sign_2;%获取有效数据的序号
        fading_distance(all(fading_distance == 0,2)) = 2^16;%无效数据序号置于65536（因为计算距离，所以无效数据序号设置巨大值）
        for i = 1:N_choose/m-2
            if fading_sign_2(i) == 0%选到衰落数据
                [~,index] = min(abs(fading_distance-i));%计算正确数据和衰落数据的距离，得到最小的正确数据位置
                Phase_unwrap_change(:,i) = Phase_unwrap_ratio(:,index);%衰落数据等于最近的正确数据该用相位率处理
            end
        end
        
%          Phase_unwrap_change_all((z-1)*n+1:z*n,:) = Phase_unwrap_change;%时空画图用
        
        %若存储相位数据，则将相位率积分回去=======================================================================================================%0610新增，将相位率积分回相位，用于存储相位
        if Phase_integral == 1
            if z == 1
                Phase_unwrap_integral(1,:) = Phase_unwrap_change(1,:);%1不变
                for i = 2:n
                    Phase_unwrap_integral(i,:) = Phase_unwrap_integral(i-1,:) + Phase_unwrap_change(i,:);%第2个开始积分
                end
            else
                Phase_unwrap_integral(1,:) = Phase_unwrap_integral(end,:) + Phase_unwrap_change(1,:);%1为上一组最后一个+相位率1
                for i = 2:n
                    Phase_unwrap_integral(i,:) = Phase_unwrap_integral(i-1,:) + Phase_unwrap_change(i,:);%第2个开始积分
                end
            end
        end%====================================================================================================================================%0610新增，将相位率积分回相位，用于存储相位
        
%         Phase_unwrap_integral_all((z-1)*n+1:z*n,:) = Phase_unwrap_integral;%时空画图用
        
        %拆成多个nn条进行画图计算
        for q = 1:n/nn
            
            if Phase_integral == 1%=============================================================================================================%0610新增，画图数据来源
                Phase_choose = Phase_unwrap_integral((q-1)*nn+1:q*nn,:);%获取独立的nn条数据，相位模式用相位画图
            else
                Phase_choose = Phase_unwrap_change((q-1)*nn+1:q*nn,:);%获取独立的nn条数据，相位率模式用相位率画图
            end%================================================================================================================================%0610新增，画图数据来源
            
            %短时能量计算
            f_start = floor(((f1/fs)*nn+1));%对应的实际开始点
            f_end = floor(((f2/fs)*nn+1));%对应的实际结束点
            f_data = abs(fft(Phase_choose(1:nn,:)));%求短时能量fft
            f_data_sum = sum(f_data(f_start:f_end,:)/(f_end - f_start)/nn);%归一化求和
            
            %瀑布图计算
            waterfall_count = (z-1)*n/nn + q;%瀑布图数据计数
            if waterfall_count <= waterfall_length %如果小于最大组数就存
                f_data_sum_all(waterfall_count,:) = f_data_sum;%存储所有数据
                f_data_sum_all(waterfall_count+1,:) = f_data_sum;%由于matlab三维画图问题,最新的一条在下边界会不显示,且有时间对应偏差,因此最新的数据存两条,有一条专门应付不显示来补偿时间偏差
                waterfall_z = flip(f_data_sum_all,1);%瀑布图最新一条在最前面,需要翻转
            else
                f_data_sum_all(waterfall_length+1,:) = f_data_sum;%存储超过需求的条数据
                f_data_sum_all(waterfall_length+2,:) = f_data_sum;%由于时间对应问题,新的存两条
                f_data_sum_all(1,:) = [];%删除最开始的一条
                waterfall_z = flip(f_data_sum_all,1);%瀑布图最新一条在最前面,需要翻转
            end
            waterfall_x = repmat(1:N_diff,[size(waterfall_z,1),1]);%三维图x轴
            waterfall_y = repmat(nn/fs*(0:size(waterfall_z,1)-1),[N_diff,1])';%三维图y轴
            waterfall_z(waterfall_z>waterfall_max) = waterfall_max;%所有大于最大值的数设置为最大值,避免空腔
            
            %频谱图计算
            spectrum_z = zeros(N_diff,nn/2+1);%预申请内存空间
            for j = 1:N_diff
                FTA = abs(fft(Phase_unwrap_change(1:nn,j))/nn);%fft
                FTA1 = FTA(1:nn/2+1);%取单点有效频谱
                FTA1(2:end-1) = 2*FTA1(2:end-1);%还原真实幅值
                spectrum_z(j,:) = FTA1;%三维图Z轴
            end
            spectrum_x = repmat(1:N_diff,[size(FTA1,1),1])';%三维图x轴
            spectrum_y = repmat(fs*(0:(nn/2))/nn,[N_diff,1]);%三维图y轴
            spectrum_z(spectrum_z>spectrum_max) = spectrum_max;%所有大于最大值的数设置为最大值,避免空腔
            
            %画图1-1,幅值图
            figure(2);
            subplot(2,1,1);cla;plot(Amplitude_mean);%寻峰画图
            title(['幅值峰值图' num2str(z)]);xlabel('采样点');ylabel('幅值');xlim([0 N]);
            
            %画图1-2,短时能量折线图
            subplot(2,1,2);plot(1:N_diff,f_data_sum);%画折线图
            title(['短时能量图' num2str(z)]);xlabel('点位');ylabel('振动强度');axis([0 N_diff 0 waterfall_max]);
            
            %画图2-1,瀑布图
            figure(3);
            subplot(2,1,1);surf(waterfall_x,waterfall_y,waterfall_z);%画图
            axis([0 N_diff 0 waterfall_length*nn/fs 0 waterfall_max]);%范围
            caxis([0 waterfall_max]);%高度范围
            colormap(jet);%颜色方案
            title(['瀑布图' num2str(waterfall_count)]);view(0,90);xlabel('点位');ylabel('时间');
            shading flat%去掉网格线
            shading interp%曲线颜色均匀过度
            cmap = colorbar;%显示colorbar
            
            %画图2-2,频谱三维图
            subplot(2,1,2);surf(spectrum_x,spectrum_y,spectrum_z);%画图
            axis([0 N_diff 0 fs/2 0 1]);%范围
            caxis([0 spectrum_max]);%高度范围
            colormap(jet);%颜色方案
            title(['频谱图' num2str(waterfall_count)]);view(0,90);xlabel('点位');ylabel('频率分布');
            shading flat%去掉网格线
            shading interp%曲线颜色均匀过度
            cmap = colorbar;%显示colorbar
            
            pause(0.2);
        end
        
        %选择的单点进行滤波画图
        figure(4);
        if Phase_integral == 1%===========================================================================================================================0610新增，根据模式选择画图方式
            audio_original = Phase_unwrap_integral(:,where);%取单点波形，相位模式用相位画波形图
        else
            audio_original = Phase_unwrap_change(:,where);%取单点波形，相位率模式用相位率画波形图
        end%==============================================================================================================================================0610新增，根据模式选择画图方式
        t = n/fs*((z-1)*n+1:z*n)/n;%x轴转为时间单位
        
        %前向后向各线性预测d个数据并拼接,线性预测阶数p_level = 300（目前测试300够用）
        ar = arburg(audio_original,p_level);%线性预测系数
        back_s = audio_original(n-p_level+1:n);%准备后向预测的引子,与p_level有关
        for i = 1:d_order
            back_s(p_level+i)=0;%预制第301个数
            for k = 1:p_level
                back_s(p_level+i) = back_s(p_level+i) - back_s(p_level+i-k) * ar(k+1);%乘系数迭代
            end
        end
        audio_back = back_s(p_level+1:p_level+d_order);%获得后向预测数据
        
        for_s = [zeros(d_order,1); audio_original(1:p_level)];%准备前向预测的引子,与p有关
        for i = 1:d_order
            for k = 1:p_level
                for_s(d_order+1-i)=for_s(d_order+1-i)-for_s(d_order+1-i+k) * ar(k+1);%乘系数迭代
            end
            for_s(d_order+1-i)=real(for_s(d_order+1-i));
        end
        audio_for = for_s(1:d_order);%获得前向预测数据
        audio_change = [audio_for;audio_original;audio_back];%数据拼接
        
        %双向滤波
        audio_filtfilt = filtfilt(d, c, audio_change);%滤波
        audio_filtfilt(1:size(d,2)) = [];%多余部分去除
        audio_filtfilt(end-size(d,2)+1:end) = [];%多余部分去除
        if t~= 1/fs%如果不是第一组的话,补充下一组首点和上一组末点之间的画图
            plot([t(1)-1/fs t(1)],[audio_filtfilt_save audio_filtfilt(1)]);
        end
        
        %画图3-1,某点位时域波形
        subplot(2,1,1);
        plot(t,audio_filtfilt, '-b');
        title('原始信号/filtfilt滤波');xlabel('时间 (秒)');ylabel('幅值');legend([num2str(where) '米']);
        hold on
        audio_filtfilt_save = audio_filtfilt(end);%解决分别画图不连续的问题
        
        %频谱分析
        window = hamming(size(audio_original,1));%汉明窗
        FTA = abs(fft(audio_original.*window)/n);%fft
        FTA1 = FTA(1:n/2+1);%取有效部分
        FTA1(2:end-1) = 2*FTA1(2:end-1);%取正确幅值
        FTA1_log = 10*log(FTA1);%对数化
        f = fs*(0:n/2)/n;%x轴转为频率单位
        
        %画图3-2,某点位频域波形
        subplot(2,1,2);plot(f,FTA1_log);title('波形频谱分析');grid on
        axis([0 fs/2 -100 20]);xlabel('频率（Hz）');ylabel('幅值');legend([num2str(where) '米']);
        
        %     %事件上报算法样例,INT方案
        %     Event(size(Event,1)+1,:) = sign(f_data_sum > Event_i);%符号化
        %     if size(Event,1) == Event_t*2
        %         Event_sum = sum(Event,1);%求和
        %         Event_where = find(Event_sum >= Event_n);%统计报警数量，上报报警位置
        %         if size(Event_where) ~= 0
        %             disp(['报警事件位置：', num2str(Event_where)]);
        %             Event = [];
        %         else
        %             Event(1,:) = [];
        %         end
        %     end
    end
    pause(0.2);
end

fclose(fid);

% %仿照sgy文件的画图方法
% parameter2 = 1:N_diff;%间隔数列
% for i = 1:N_diff
%     audio_sgy_change(:,i) = Phase_unwrap_integral_all(:,i) + parameter2(i);%每条数据分开
% end
% figure(6)
% for i = 1:N_diff
%     plot(audio_sgy_change(:,i));%画图
%     hold on
% end
% axis([0 n*z 0 N_diff+1]);%范围限制
% view ([90,90]);%旋转方向
% title('sgy模拟画图');%名称
